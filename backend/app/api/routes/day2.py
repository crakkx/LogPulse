"""Day 2 API: run correlation/prediction/recommendation on a finished Day 1 run, read results, ask the advisor."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

import json

from app.day2.advisor_agent import ask_advisor, ask_in_session, create_session, load_session
from app.day2.artifacts import Day1RunNotFound, day1_run_dir, list_day1_runs
from app.day2.pipeline import dispatch_pipeline, read_status
from app.day2.workflow import run_day2
from app.db.session import get_db
from app.models.analysis import AnalysisRun
from app.models.uploaded_file import UploadedFile

router = APIRouter(prefix="/api/v1/day2", tags=["day2_incident_intelligence"])
# SQLite safety (WAL + queued writers) is opt-in: start the server with scripts/sqlite_safe.py.
# It is deliberately NOT installed on import, so Day 1 behaviour and tests are unchanged.


class Day2RunRequest(BaseModel):
    use_llm: bool = True
    horizon_windows: Optional[int] = Field(default=None, ge=1, le=60)
    gap_seconds: Optional[float] = Field(default=None, gt=0, le=86400)
    as_of: Optional[str] = Field(default=None, description="Replay: only data up to this ISO timestamp is visible")


class AdvisorMessage(BaseModel):
    role: str
    content: str


class AdvisorRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    history: List[AdvisorMessage] = Field(default_factory=list)
    use_llm: bool = True


def _provider_or_none(use_llm: bool):
    if not use_llm:
        return None
    try:
        from app.llm.providers.factory import get_llm_provider

        return get_llm_provider()
    except Exception:
        return None


@router.get("/runs")
def list_runs() -> List[Dict[str, Any]]:
    """Finished Day 1 runs that Day 2 can build on (newest first), with a flag if Day 2 already ran."""
    return list_day1_runs()


@router.post("/runs/{analysis_run_id}/run")
def start_day2(analysis_run_id: str, body: Optional[Day2RunRequest] = None) -> Dict[str, Any]:
    body = body or Day2RunRequest()
    cfg: Dict[str, Any] = {}
    if body.horizon_windows:
        cfg["horizon_windows"] = body.horizon_windows
    if body.gap_seconds:
        cfg["gap_seconds"] = body.gap_seconds
    try:
        return run_day2(analysis_run_id, provider=_provider_or_none(body.use_llm), use_llm=body.use_llm, config=cfg, as_of=body.as_of)
    except Day1RunNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _summary(analysis_run_id: str) -> Dict[str, Any]:
    p = day1_run_dir(analysis_run_id) / "day2" / "day2_summary.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Day 2 has not been run for this analysis yet.")
    return json.loads(p.read_text(encoding="utf-8"))


@router.get("/runs/{analysis_run_id}/summary")
def get_summary(analysis_run_id: str) -> Dict[str, Any]:
    return _summary(analysis_run_id)


@router.get("/runs/{analysis_run_id}/incidents")
def get_incidents(analysis_run_id: str, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
    items = (_summary(analysis_run_id).get("correlation") or {}).get("incidents") or []
    page, page_size = max(page, 1), min(max(page_size, 1), 100)
    return {"total": len(items), "page": page, "page_size": page_size, "items": items[(page - 1) * page_size: page * page_size]}


@router.get("/runs/{analysis_run_id}/incidents/{incident_id}")
def get_incident(analysis_run_id: str, incident_id: str) -> Dict[str, Any]:
    for i in (_summary(analysis_run_id).get("correlation") or {}).get("incidents") or []:
        if i["incident_id"].lower() == incident_id.lower():
            return i
    raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")


@router.get("/runs/{analysis_run_id}/predictions")
def get_predictions(analysis_run_id: str) -> Dict[str, Any]:
    return _summary(analysis_run_id).get("prediction") or {}


@router.get("/runs/{analysis_run_id}/recommendations")
def get_recommendations(analysis_run_id: str) -> Dict[str, Any]:
    return _summary(analysis_run_id).get("recommendation") or {}


@router.get("/runs/{analysis_run_id}/validation")
def get_validation(analysis_run_id: str) -> Dict[str, Any]:
    return _summary(analysis_run_id).get("validation") or {}


@router.get("/runs/{analysis_run_id}/trace")
def get_trace(analysis_run_id: str) -> Dict[str, Any]:
    s = _summary(analysis_run_id)
    return {"plan": s.get("plan"), "retries": s.get("retries"), "trace": s.get("agent_trace") or []}


@router.get("/runs/{analysis_run_id}/report.md", response_class=PlainTextResponse)
def get_report_md(analysis_run_id: str) -> str:
    p = day1_run_dir(analysis_run_id) / "day2" / "day2_summary.md"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Day 2 has not been run for this analysis yet.")
    return p.read_text(encoding="utf-8")


class SessionCreate(BaseModel):
    analysis_run_id: str


class SessionMessage(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    use_llm: bool = True


@router.post("/advisor/sessions", status_code=201)
def advisor_create_session(body: SessionCreate) -> Dict[str, Any]:
    try:
        return create_session(body.analysis_run_id)
    except (Day1RunNotFound, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/advisor/sessions/{session_id}/messages")
def advisor_messages(session_id: str) -> Dict[str, Any]:
    try:
        return load_session(session_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/advisor/sessions/{session_id}/messages")
def advisor_send(session_id: str, body: SessionMessage) -> Dict[str, Any]:
    try:
        return ask_in_session(session_id, body.question, provider=_provider_or_none(body.use_llm), use_llm=body.use_llm)
    except (Day1RunNotFound, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/runs/{analysis_run_id}/advisor")
def advisor(analysis_run_id: str, body: AdvisorRequest) -> Dict[str, Any]:
    try:
        return ask_advisor(
            analysis_run_id,
            body.question,
            history=[m.model_dump() for m in body.history],
            provider=_provider_or_none(body.use_llm),
            use_llm=body.use_llm,
        )
    except (Day1RunNotFound, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------- one-click pipeline: uploaded file -> parse -> Day 1 -> Day 2 ----------------
class PipelineRequest(BaseModel):
    uploaded_file_id: str
    use_llm: bool = True
    run_label: Optional[str] = Field(default=None, max_length=128)
    window_seconds: List[int] = Field(default_factory=lambda: [60, 300])


@router.post("/pipeline", status_code=202)
def start_pipeline(body: PipelineRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Create a Day 1 run for an uploaded raw log and run Day 1 + Day 2 automatically in the background."""
    uf = db.scalar(select(UploadedFile).where(UploadedFile.id == body.uploaded_file_id))
    if uf is None:
        raise HTTPException(status_code=404, detail=f"Uploaded file '{body.uploaded_file_id}' not found")
    run = AnalysisRun(
        uploaded_file_id=uf.id,
        dataset=uf.detected_format or "unknown",
        run_id=(body.run_label or Path(uf.original_filename).stem)[:128],
        status="queued",
        current_phase="queued",
        progress=0.0,
        config={
            "window_seconds": body.window_seconds,
            "use_llm_classification": body.use_llm,
            "use_llm_planning": body.use_llm,
            "enable_isolation_forest": True,
            "enable_sequence_analysis": True,
            "max_reinvestigations": 2,
            "pipeline": "day1+day2",
        },
    )
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()  # release the connection before the background job starts writing
    mode = dispatch_pipeline(run_id, body.use_llm, background_tasks)
    return {"analysis_run_id": run_id, "dispatch": mode, "status_url": f"/api/v1/day2/pipeline/{run_id}"}


@router.get("/pipeline/{analysis_run_id}")
def pipeline_status(analysis_run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = db.scalar(select(AnalysisRun).where(AnalysisRun.id == analysis_run_id))
    if run is None:
        raise HTTPException(status_code=404, detail=f"Analysis run '{analysis_run_id}' not found")
    st = read_status(analysis_run_id) or {"stage": "unknown"}
    return {
        "analysis_run_id": run.id,
        "file": run.uploaded_file_id,
        "dataset": run.dataset,
        "run_label": run.run_id,
        "stage": st.get("stage"),
        "error": st.get("error") or (run.error_message if st.get("failed_in") == "day1" else None),
        "failed_in": st.get("failed_in"),
        "day1": {
            "status": run.status,
            "phase": run.current_phase,
            "progress": run.progress,
            "verified_anomalies": run.verified_anomalies,
            "total_anomalies": run.total_anomalies,
            "tool_calls": run.tool_call_count,
            "llm_calls": run.llm_call_count,
        },
        "headline": st.get("headline"),
        "updated_at": st.get("updated_at"),
    }
