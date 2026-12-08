"""FastAPI endpoints for Day 1 Multi-Agent Analysis, Live Agent Traces, Anomalies, Templates, Baselines, and Reports."""
import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pyarrow.parquet as pq
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agents.contracts.schemas import (
    TERMINAL_ANALYSIS_STATUSES,
    AnalysisRunCreateRequest,
    AnalysisRunResponse,
)
from app.db.session import get_db, get_session_factory
from app.llm.providers.factory import get_llm_provider
from app.models.analysis import (
    AgentExecutionTrace,
    AgentTask,
    AgentToolCall,
    AnalysisRun,
    AnomalyFinding,
    BaselineVersionRecord,
    CorrelatedEventGroup,
    Day1Report,
    DetectorModelRecord,
    DetectorRunRecord,
    EventClassificationRecord,
    EventTemplateRecord,
    FeatureDefinitionRecord,
    IncidentPrediction,
    RemediationRecommendation,
    ValidationResultRecord,
)
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.services.event_intelligence.embeddings import search_similar_templates
from app.workers.queue import enqueue_analysis_run

router = APIRouter(prefix="/api/v1/analysis", tags=["multi_agent_analysis"])


def _serialize_run(run: AnalysisRun) -> AnalysisRunResponse:
    duration_sec: Optional[float] = None
    if run.started_at and run.completed_at:
        duration_sec = round((run.completed_at - run.started_at).total_seconds(), 3)
    return AnalysisRunResponse(
        id=run.id,
        processing_job_id=run.processing_job_id,
        uploaded_file_id=run.uploaded_file_id,
        dataset=run.dataset,
        run_id=run.run_id,
        baseline_run_id=run.baseline_run_id,
        status=run.status,
        current_phase=run.current_phase,
        progress=run.progress,
        config=run.config or {},
        analysis_plan=run.analysis_plan or {},
        schema_profile=run.schema_profile or {},
        artifact_paths=run.artifact_paths or {},
        total_anomalies=run.total_anomalies,
        verified_anomalies=run.verified_anomalies,
        unresolved_findings=run.unresolved_findings,
        tool_call_count=run.tool_call_count,
        llm_call_count=run.llm_call_count,
        error_message=run.error_message,
        cancel_requested=run.cancel_requested,
        created_at=run.created_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
        duration_seconds=duration_sec,
    )


def _get_run_or_404(db: Session, run_id: str) -> AnalysisRun:
    run = db.scalar(select(AnalysisRun).where(AnalysisRun.id == run_id))
    if run is None:
        run = db.scalar(
            select(AnalysisRun)
            .where(AnalysisRun.run_id == run_id)
            .order_by(AnalysisRun.created_at.desc())
        )
    if run is None:
        raise HTTPException(status_code=404, detail=f"Analysis run '{run_id}' not found")
    return run


@router.post("/runs", response_model=AnalysisRunResponse, status_code=status.HTTP_202_ACCEPTED)
def start_analysis_run(
    payload: AnalysisRunCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> AnalysisRunResponse:
    if not payload.processing_job_id and not payload.uploaded_file_id:
        raise HTTPException(
            status_code=400,
            detail="Provide either 'processing_job_id' (already parsed CSV) or 'uploaded_file_id' (raw log).",
        )

    dataset = "unknown"
    run_label = payload.run_id or ""
    uploaded_file_id = payload.uploaded_file_id
    processing_job_id = payload.processing_job_id

    if processing_job_id:
        job = db.scalar(
            select(ProcessingJob)
            .options(
                selectinload(ProcessingJob.uploaded_file),
                selectinload(ProcessingJob.parser_version).selectinload(ParserVersion.log_format),
            )
            .where(ProcessingJob.id == processing_job_id)
        )
        if job is None:
            raise HTTPException(status_code=404, detail=f"ProcessingJob '{processing_job_id}' not found")
        if not job.output_csv_path or not Path(job.output_csv_path).exists():
            raise HTTPException(
                status_code=400,
                detail=f"ProcessingJob '{processing_job_id}' does not have an extracted CSV artifact yet.",
            )
        uploaded_file_id = job.uploaded_file_id
        if job.parser_version and job.parser_version.log_format:
            dataset = job.parser_version.log_format.name
        elif job.uploaded_file and job.uploaded_file.detected_format:
            dataset = job.uploaded_file.detected_format
        if not run_label:
            run_label = job.run_id or f"analysis_{job.id[:8]}"
    elif uploaded_file_id:
        uf = db.scalar(select(UploadedFile).where(UploadedFile.id == uploaded_file_id))
        if uf is None:
            raise HTTPException(status_code=404, detail=f"UploadedFile '{uploaded_file_id}' not found")
        dataset = uf.detected_format or "unknown"
        if not run_label:
            run_label = Path(uf.original_filename).stem

    run = AnalysisRun(
        processing_job_id=processing_job_id,
        uploaded_file_id=uploaded_file_id,
        dataset=dataset,
        run_id=run_label[:128],
        baseline_run_id=payload.baseline_run_id,
        status="queued",
        current_phase="queued",
        progress=0.0,
        config={
            "window_seconds": payload.window_seconds,
            "use_llm_classification": payload.use_llm_classification,
            "use_llm_planning": payload.use_llm_classification,
            "enable_isolation_forest": payload.enable_isolation_forest,
            "enable_sequence_analysis": payload.enable_sequence_analysis,
            "max_reinvestigations": payload.max_reinvestigations,
        },
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    enqueue_analysis_run(run.id, background_tasks=background_tasks)
    db.refresh(run)
    return _serialize_run(run)


@router.get("/runs", response_model=List[AnalysisRunResponse])
def list_analysis_runs(
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
) -> List[AnalysisRunResponse]:
    rows = db.scalars(
        select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(limit)
    ).all()
    return [_serialize_run(r) for r in rows]


@router.get("/runs/{run_id}", response_model=AnalysisRunResponse)
def get_analysis_run(run_id: str, db: Session = Depends(get_db)) -> AnalysisRunResponse:
    run = _get_run_or_404(db, run_id)
    return _serialize_run(run)


@router.post("/runs/{run_id}/cancel", response_model=AnalysisRunResponse)
def cancel_analysis_run(run_id: str, db: Session = Depends(get_db)) -> AnalysisRunResponse:
    run = _get_run_or_404(db, run_id)
    if run.status not in TERMINAL_ANALYSIS_STATUSES:
        run.cancel_requested = True
        if run.status == "queued":
            run.status = "cancelled"
            run.current_phase = "cancelled"
        db.commit()
        db.refresh(run)
    return _serialize_run(run)


@router.get("/runs/{run_id}/events")
async def stream_analysis_events(run_id: str, db: Session = Depends(get_db)) -> StreamingResponse:
    run = _get_run_or_404(db, run_id)
    resolved_id = run.id

    def _build_snapshot(s: Session) -> Dict[str, Any]:
        r = _get_run_or_404(s, resolved_id)
        traces = s.scalars(
            select(AgentExecutionTrace)
            .where(AgentExecutionTrace.analysis_run_id == resolved_id)
            .order_by(AgentExecutionTrace.started_at.asc())
        ).all()
        tool_cnt = len(
            s.scalars(
                select(AgentToolCall.id).where(AgentToolCall.analysis_run_id == resolved_id)
            ).all()
        )
        return {
            "run": _serialize_run(r).model_dump(mode="json"),
            "traces_count": len(traces),
            "tool_calls_count": tool_cnt,
            "latest_agent": traces[-1].agent_name if traces else None,
        }

    initial = _build_snapshot(db)

    async def gen():
        yield f"data: {json.dumps(initial)}\n\n"
        if initial["run"]["status"] in TERMINAL_ANALYSIS_STATUSES:
            return
        last_sig = (
            initial["run"]["status"],
            initial["run"]["current_phase"],
            initial["traces_count"],
            initial["tool_calls_count"],
        )
        session_factory = get_session_factory()
        for _ in range(300):
            await asyncio.sleep(0.5)
            with session_factory() as s:
                snap = _build_snapshot(s)
            sig = (
                snap["run"]["status"],
                snap["run"]["current_phase"],
                snap["traces_count"],
                snap["tool_calls_count"],
            )
            if sig != last_sig:
                last_sig = sig
                yield f"data: {json.dumps(snap)}\n\n"
            if snap["run"]["status"] in TERMINAL_ANALYSIS_STATUSES:
                return

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/runs/{run_id}/trace")
def get_analysis_trace(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    traces = db.scalars(
        select(AgentExecutionTrace)
        .options(selectinload(AgentExecutionTrace.tool_calls))
        .where(AgentExecutionTrace.analysis_run_id == run.id)
        .order_by(AgentExecutionTrace.started_at.asc())
    ).all()
    validations = db.scalars(
        select(ValidationResultRecord)
        .where(ValidationResultRecord.analysis_run_id == run.id)
        .order_by(ValidationResultRecord.created_at.asc())
    ).all()

    return {
        "analysis_run_id": run.id,
        "status": run.status,
        "traces": [
            {
                "id": t.id,
                "agent_name": t.agent_name,
                "execution_id": t.execution_id,
                "parent_task": t.parent_task,
                "parallel_group": t.parallel_group,
                "status": t.status,
                "routing_decision": t.routing_decision,
                "decision_summary": t.decision_summary,
                "findings_produced": t.findings_produced,
                "evidence_requested": t.evidence_requested,
                "validation_result": t.validation_result,
                "retry_attempt": t.retry_attempt,
                "llm_model": t.llm_model,
                "prompt_tokens": t.prompt_tokens,
                "completion_tokens": t.completion_tokens,
                "total_tokens": t.total_tokens,
                "latency_ms": t.latency_ms,
                "started_at": t.started_at,
                "completed_at": t.completed_at,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "tool_name": tc.tool_name,
                        "sanitized_args": tc.sanitized_args,
                        "output_summary": tc.output_summary,
                        "status": tc.status,
                        "latency_ms": tc.latency_ms,
                        "created_at": tc.created_at,
                    }
                    for tc in t.tool_calls
                ],
            }
            for t in traces
        ],
        "validation_results": [
            {
                "anomaly_id": v.anomaly_id,
                "validation_status": v.validation_status,
                "verified_claims": v.verified_claims,
                "unsupported_claims": v.unsupported_claims,
                "requested_reinvestigation": v.requested_reinvestigation,
                "attempt_number": v.attempt_number,
            }
            for v in validations
        ],
    }


@router.get("/runs/{run_id}/agents")
def get_analysis_agents(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Per-agent summary view powering the React Flow Live Orchestration Graph."""
    run = _get_run_or_404(db, run_id)
    traces = db.scalars(
        select(AgentExecutionTrace)
        .options(selectinload(AgentExecutionTrace.tool_calls))
        .where(AgentExecutionTrace.analysis_run_id == run.id)
        .order_by(AgentExecutionTrace.started_at.asc())
    ).all()
    tasks = db.scalars(
        select(AgentTask)
        .where(AgentTask.analysis_run_id == run.id)
        .order_by(AgentTask.started_at.asc())
    ).all()

    agent_names = [
        "supervisor", "ingestion", "log_analysis", "metric_intelligence", "evidence_insight",
        "correlation_agent", "prediction_agent", "recommendation_agent",
    ]
    agents_map: Dict[str, Dict[str, Any]] = {}
    skipped_methods = {
        m.get("method", "")
        for m in (run.schema_profile or {}).get("skipped_methods", [])
    }

    for name in agent_names:
        ag_traces = [t for t in traces if t.agent_name == name]
        ag_tasks = [tk for tk in tasks if tk.agent_name == name]
        latest = ag_traces[-1] if ag_traces else None
        latest_task = ag_tasks[-1] if ag_tasks else None
        tool_calls = [tc for t in ag_traces for tc in t.tool_calls]
        total_latency = round(sum(t.latency_ms for t in ag_traces), 2)
        findings_sum = sum(t.findings_produced for t in ag_traces)

        status_val = "pending"
        if latest:
            status_val = latest.status
        elif run.status in TERMINAL_ANALYSIS_STATUSES:
            status_val = "skipped"

        agents_map[name] = {
            "agent_name": name,
            "status": status_val,
            "current_task": latest_task.task_type if latest_task else None,
            "latest_tool": tool_calls[-1].tool_name if tool_calls else None,
            "tool_calls_count": len(tool_calls),
            "duration_ms": total_latency,
            "findings_count": findings_sum,
            "retries": max(0, len(ag_traces) - 1) if name != "supervisor" else 0,
            "parallel_group": latest.parallel_group if latest else None,
            "decisions": [
                {
                    "id": t.id,
                    "decision_summary": t.decision_summary,
                    "routing_decision": t.routing_decision,
                    "validation_result": t.validation_result,
                    "evidence_requested": t.evidence_requested,
                    "latency_ms": t.latency_ms,
                    "retry_attempt": t.retry_attempt,
                    "tool_calls": [
                        {
                            "tool_name": tc.tool_name,
                            "sanitized_args": tc.sanitized_args,
                            "output_summary": tc.output_summary,
                            "status": tc.status,
                            "latency_ms": tc.latency_ms,
                        }
                        for tc in t.tool_calls
                    ],
                }
                for t in ag_traces
            ],
        }

    return {
        "analysis_run_id": run.id,
        "status": run.status,
        "agents": agents_map,
        "has_reinvestigation": any(
            t.agent_name in ("log_analysis", "metric_intelligence") and t.retry_attempt > 0
            for t in traces
        ) or any(bool(t.evidence_requested) for t in traces if t.agent_name == "evidence_insight"),
    }


@router.get("/runs/{run_id}/anomalies")
def list_analysis_anomalies(
    run_id: str,
    service: Optional[str] = None,
    component: Optional[str] = None,
    severity: Optional[str] = None,
    detector: Optional[str] = None,
    validation_status: Optional[str] = None,
    anomaly_type: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    stmt = select(AnomalyFinding).where(AnomalyFinding.analysis_run_id == run.id)
    if service:
        stmt = stmt.where(AnomalyFinding.affected_service == service)
    if component:
        stmt = stmt.where(AnomalyFinding.affected_component == component)
    if severity:
        stmt = stmt.where(AnomalyFinding.severity == severity)
    if validation_status:
        stmt = stmt.where(AnomalyFinding.validation_status == validation_status)
    if anomaly_type:
        stmt = stmt.where(AnomalyFinding.anomaly_type == anomaly_type)

    all_rows = db.scalars(stmt.order_by(AnomalyFinding.anomaly_score.desc())).all()
    if detector:
        all_rows = [r for r in all_rows if detector in (r.detected_by or [])]

    total = len(all_rows)
    start = (page - 1) * page_size
    sliced = all_rows[start : start + page_size]

    return {
        "analysis_run_id": run.id,
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": a.id,
                "anomaly_id": a.anomaly_id,
                "dataset": a.dataset,
                "run_id": a.run_id,
                "title": a.title,
                "anomaly_type": a.anomaly_type,
                "affected_service": a.affected_service,
                "affected_component": a.affected_component,
                "window_start": a.window_start,
                "window_end": a.window_end,
                "severity": a.severity,
                "anomaly_score": a.anomaly_score,
                "detected_by": a.detected_by,
                "metrics": a.metrics,
                "supporting_log_ids": a.supporting_log_ids,
                "evidence_summary": a.evidence_summary,
                "early_warning_signal": a.early_warning_signal,
                "validation_status": a.validation_status,
                "limitations": a.limitations,
            }
            for a in sliced
        ],
    }


@router.get("/runs/{run_id}/anomalies/{anomaly_id}")
def get_analysis_anomaly_detail(
    run_id: str, anomaly_id: str, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    af = db.scalar(
        select(AnomalyFinding)
        .options(selectinload(AnomalyFinding.evidences))
        .where(
            AnomalyFinding.analysis_run_id == run.id,
            AnomalyFinding.anomaly_id == anomaly_id,
        )
    )
    if af is None:
        raise HTTPException(status_code=404, detail=f"Anomaly '{anomaly_id}' not found")
    val_res = db.scalars(
        select(ValidationResultRecord).where(
            ValidationResultRecord.analysis_run_id == run.id,
            ValidationResultRecord.anomaly_id == anomaly_id,
        )
    ).all()
    return {
        "anomaly": {
            "id": af.id,
            "anomaly_id": af.anomaly_id,
            "dataset": af.dataset,
            "run_id": af.run_id,
            "title": af.title,
            "anomaly_type": af.anomaly_type,
            "affected_service": af.affected_service,
            "affected_component": af.affected_component,
            "window_start": af.window_start,
            "window_end": af.window_end,
            "severity": af.severity,
            "anomaly_score": af.anomaly_score,
            "detected_by": af.detected_by,
            "metrics": af.metrics,
            "supporting_log_ids": af.supporting_log_ids,
            "evidence_summary": af.evidence_summary,
            "early_warning_signal": af.early_warning_signal,
            "validation_status": af.validation_status,
            "limitations": af.limitations,
        },
        "validation_history": [
            {
                "attempt_number": v.attempt_number,
                "validation_status": v.validation_status,
                "verified_claims": v.verified_claims,
                "unsupported_claims": v.unsupported_claims,
                "requested_reinvestigation": v.requested_reinvestigation,
            }
            for v in val_res
        ],
        "evidence": [
            {
                "log_id": ev.log_id,
                "source_file": ev.source_file,
                "line_number": ev.line_number,
                "timestamp": ev.timestamp,
                "service": ev.service,
                "component": ev.component,
                "level": ev.level,
                "raw_log": ev.raw_log,
            }
            for ev in af.evidences
        ],
    }


@router.get("/runs/{run_id}/anomalies/{anomaly_id}/evidence")
def get_analysis_anomaly_evidence(
    run_id: str, anomaly_id: str, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    detail = get_analysis_anomaly_detail(run_id, anomaly_id, db)
    return {"anomaly_id": anomaly_id, "evidence": detail["evidence"]}


@router.get("/runs/{run_id}/templates")
def get_analysis_templates(
    run_id: str,
    search: Optional[str] = None,
    novel_only: bool = False,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    paths = run.artifact_paths or {}

    templates_data: List[Dict[str, Any]] = []
    tpl_json = paths.get("event_templates_json")
    if tpl_json and Path(tpl_json).exists():
        templates_data = json.loads(Path(tpl_json).read_text(encoding="utf-8")).get("templates", [])

    cls_by_id: Dict[str, Dict[str, Any]] = {}
    cls_json = paths.get("event_classifications_json")
    cls_meta: Dict[str, Any] = {}
    if cls_json and Path(cls_json).exists():
        raw_cls = json.loads(Path(cls_json).read_text(encoding="utf-8"))
        cls_meta = {
            "model_version": raw_cls.get("model_version"),
            "cache_hits": raw_cls.get("cache_hits", 0),
            "llm_calls": raw_cls.get("llm_calls", 0),
        }
        for c in raw_cls.get("classifications", []):
            cls_by_id[c["event_id"]] = c

    db_tpls = {
        et.event_id: et.semantic_novelty_score
        for et in db.scalars(
            select(EventTemplateRecord).where(EventTemplateRecord.analysis_run_id == run.id)
        ).all()
    }

    similar_hits: List[Dict[str, Any]] = []
    if search and search.strip() and paths.get("embeddings_npz"):
        similar_hits = search_similar_templates(
            search.strip(), Path(paths["embeddings_npz"]), top_k=10
        )
        sim_scores = {h["event_id"]: h["cosine_similarity"] for h in similar_hits}
    else:
        sim_scores = {}

    merged: List[Dict[str, Any]] = []
    for t in templates_data:
        if novel_only and not t.get("is_novel"):
            continue
        eid = t["event_id"]
        if search and search.strip():
            # Include semantic similarity matches OR literal substring matches
            if eid not in sim_scores and search.lower() not in t["template_text"].lower():
                continue
        merged.append(
            {
                **t,
                "semantic_novelty_score": db_tpls.get(eid, 0.0),
                "similarity_score": sim_scores.get(eid),
                "classification": cls_by_id.get(eid),
            }
        )

    if search and sim_scores:
        merged.sort(key=lambda x: -(x.get("similarity_score") or 0.0))

    return {
        "analysis_run_id": run.id,
        "classification_metadata": cls_meta,
        "total_templates": len(templates_data),
        "similar_search_hits": similar_hits,
        "items": merged,
    }


@router.get("/runs/{run_id}/metrics")
def get_analysis_metrics(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    paths = run.artifact_paths or {}
    det_path = paths.get("detector_results_json")
    det_data = json.loads(Path(det_path).read_text(encoding="utf-8")) if det_path and Path(det_path).exists() else {}

    det_runs = db.scalars(
        select(DetectorRunRecord).where(DetectorRunRecord.analysis_run_id == run.id)
    ).all()
    det_models = db.scalars(
        select(DetectorModelRecord).where(DetectorModelRecord.analysis_run_id == run.id)
    ).all()

    return {
        "analysis_run_id": run.id,
        "detector_results": det_data,
        "detector_runs": [
            {
                "detector_type": dr.detector_type,
                "service": dr.service,
                "window_seconds": dr.window_seconds,
                "windows_evaluated": dr.windows_evaluated,
                "anomalies_flagged": dr.anomalies_flagged,
                "summary": dr.summary,
            }
            for dr in det_runs
        ],
        "trained_models": [
            {
                "service": m.service,
                "detector_type": m.detector_type,
                "feature_names": m.feature_names,
                "training_window_count": m.training_window_count,
                "random_seed": m.random_seed,
                "threshold": m.threshold,
                "training_period": m.training_period,
            }
            for m in det_models
        ],
    }


@router.get("/runs/{run_id}/baselines")
def get_analysis_baselines(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    rows = db.scalars(
        select(BaselineVersionRecord).where(BaselineVersionRecord.analysis_run_id == run.id)
    ).all()
    return {
        "analysis_run_id": run.id,
        "items": [
            {
                "id": b.id,
                "dataset": b.dataset,
                "service": b.service,
                "window_seconds": b.window_seconds,
                "reference_type": b.reference_type,
                "reference_period_start": b.reference_period_start,
                "reference_period_end": b.reference_period_end,
                "window_count": b.window_count,
                "feature_stats": b.feature_stats,
                "limitations": b.limitations,
            }
            for b in rows
        ],
    }


@router.get("/runs/{run_id}/features")
def get_analysis_features(
    run_id: str,
    window_seconds: Optional[int] = None,
    service: Optional[str] = None,
    limit: int = Query(default=250, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    defs = db.scalars(
        select(FeatureDefinitionRecord).where(FeatureDefinitionRecord.analysis_run_id == run.id)
    ).all()
    feat_path = (run.artifact_paths or {}).get("window_features_parquet")
    window_rows: List[Dict[str, Any]] = []
    if feat_path and Path(feat_path).exists():
        rows = pq.read_table(feat_path).to_pylist()
        for r in rows:
            if window_seconds is not None and int(r["window_seconds"]) != window_seconds:
                continue
            if service and str(r["service"]) != service:
                continue
            window_rows.append(r)
            if len(window_rows) >= limit:
                break

    return {
        "analysis_run_id": run.id,
        "feature_definitions": [
            {
                "feature_name": fd.feature_name,
                "source_field": fd.source_field,
                "aggregation": fd.aggregation,
                "unit": fd.unit,
                "rationale": fd.rationale,
                "selected_by": fd.selected_by,
                "availability_pct": fd.availability_pct,
            }
            for fd in defs
        ],
        "window_rows": window_rows,
    }


@router.get("/runs/{run_id}/summary")
def get_analysis_summary(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    rep = db.scalar(select(Day1Report).where(Day1Report.analysis_run_id == run.id))
    if rep is None:
        raise HTTPException(
            status_code=404,
            detail=f"Day 1 summary report for analysis run '{run.id}' is not ready yet",
        )
    return rep.summary_payload


@router.get("/runs/{run_id}/download")
def download_analysis_artifact(
    run_id: str,
    artifact: str = Query(
        default="summary_md",
        pattern="^(summary_md|summary_json|anomalies|evidence|agent_trace|templates|classifications|baselines|detector_results|enriched_parquet|features_parquet)$",
    ),
    db: Session = Depends(get_db),
):
    run = _get_run_or_404(db, run_id)
    key_map = {
        "summary_md": ("day1_summary_md", "text/markdown", f"day1_summary_{run.id[:8]}.md"),
        "summary_json": ("day1_summary_json", "application/json", f"day1_summary_{run.id[:8]}.json"),
        "anomalies": ("anomalies_json", "application/json", f"anomalies_{run.id[:8]}.json"),
        "evidence": ("evidence_json", "application/json", f"evidence_{run.id[:8]}.json"),
        "agent_trace": ("agent_trace_json", "application/json", f"agent_trace_{run.id[:8]}.json"),
        "templates": ("event_templates_json", "application/json", f"event_templates_{run.id[:8]}.json"),
        "classifications": ("event_classifications_json", "application/json", f"event_classifications_{run.id[:8]}.json"),
        "baselines": ("baselines_json", "application/json", f"baselines_{run.id[:8]}.json"),
        "detector_results": ("detector_results_json", "application/json", f"detector_results_{run.id[:8]}.json"),
        "enriched_parquet": ("enriched_logs_parquet", "application/octet-stream", f"enriched_logs_{run.id[:8]}.parquet"),
        "features_parquet": ("window_features_parquet", "application/octet-stream", f"window_features_{run.id[:8]}.parquet"),
    }
    path_key, media_type, filename = key_map[artifact]
    file_path_str = (run.artifact_paths or {}).get(path_key)
    if not file_path_str or not Path(file_path_str).exists():
        raise HTTPException(status_code=404, detail=f"Artifact '{artifact}' not available for run '{run.id}'")

    if artifact == "summary_md":
        return PlainTextResponse(
            content=Path(file_path_str).read_text(encoding="utf-8"),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    return FileResponse(path=file_path_str, media_type=media_type, filename=filename)


# ---------------------------------------------------------------------------
# Day 2: Correlation, Predictions, Recommendations, Advisor
# ---------------------------------------------------------------------------


@router.get("/runs/{run_id}/correlation")
def get_correlation_groups(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    groups = db.scalars(
        select(CorrelatedEventGroup)
        .where(CorrelatedEventGroup.analysis_run_id == run.id)
        .order_by(CorrelatedEventGroup.created_at)
    ).all()
    return {
        "analysis_run_id": run.id,
        "total": len(groups),
        "groups": [
            {
                "id": g.id,
                "group_label": g.group_label,
                "affected_services": g.affected_services,
                "anomaly_ids": g.anomaly_ids,
                "window_start": g.window_start,
                "window_end": g.window_end,
                "correlation_type": g.correlation_type,
                "event_timeline": g.event_timeline,
                "context_enrichment": g.context_enrichment,
                "created_at": g.created_at.isoformat(),
            }
            for g in groups
        ],
    }


@router.get("/runs/{run_id}/predictions")
def get_incident_predictions(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    preds = db.scalars(
        select(IncidentPrediction)
        .where(IncidentPrediction.analysis_run_id == run.id)
        .order_by(IncidentPrediction.risk_score.desc())
    ).all()
    return {
        "analysis_run_id": run.id,
        "total": len(preds),
        "predictions": [
            {
                "id": p.id,
                "title": p.title,
                "risk_level": p.risk_level,
                "risk_score": p.risk_score,
                "affected_services": p.affected_services,
                "prediction_basis": p.prediction_basis,
                "time_to_failure_estimate": p.time_to_failure_estimate,
                "confidence": p.confidence,
                "trend_direction": p.trend_direction,
                "evidence_summary": p.evidence_summary,
                "supporting_anomaly_ids": p.supporting_anomaly_ids,
                "created_at": p.created_at.isoformat(),
            }
            for p in preds
        ],
    }


@router.get("/runs/{run_id}/recommendations")
def get_recommendations(run_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    recs = db.scalars(
        select(RemediationRecommendation)
        .where(RemediationRecommendation.analysis_run_id == run.id)
        .order_by(RemediationRecommendation.created_at)
    ).all()
    priority_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    recs_list = sorted(
        [
            {
                "id": r.id,
                "action_title": r.action_title,
                "action_description": r.action_description,
                "action_type": r.action_type,
                "priority": r.priority,
                "target_service": r.target_service,
                "rationale": r.rationale,
                "expected_impact": r.expected_impact,
                "confidence": r.confidence,
                "evidence_refs": r.evidence_refs,
                "prediction_id": r.prediction_id,
                "created_at": r.created_at.isoformat(),
            }
            for r in recs
        ],
        key=lambda r: priority_order.get(r["priority"], 2),
    )
    return {"analysis_run_id": run.id, "total": len(recs_list), "recommendations": recs_list}


@router.post("/runs/{run_id}/advisor")
def advisor_query(
    run_id: str,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    run = _get_run_or_404(db, run_id)
    query = str(payload.get("query", "")).strip()
    if not query:
        raise HTTPException(status_code=400, detail="'query' field is required.")

    anomalies = db.scalars(
        select(AnomalyFinding)
        .where(
            AnomalyFinding.analysis_run_id == run.id,
            AnomalyFinding.validation_status == "verified",
        )
        .limit(10)
    ).all()
    preds = db.scalars(
        select(IncidentPrediction)
        .where(IncidentPrediction.analysis_run_id == run.id)
        .limit(5)
    ).all()
    recs = db.scalars(
        select(RemediationRecommendation)
        .where(RemediationRecommendation.analysis_run_id == run.id)
        .limit(5)
    ).all()

    context = {
        "dataset": run.dataset,
        "run_id": run.run_id,
        "verified_anomalies": [
            {
                "title": a.title,
                "severity": a.severity,
                "service": a.affected_service,
                "score": a.anomaly_score,
                "summary": a.evidence_summary,
            }
            for a in anomalies
        ],
        "predictions": [
            {
                "title": p.title,
                "risk_level": p.risk_level,
                "evidence": p.evidence_summary,
                "time_to_failure": p.time_to_failure_estimate,
            }
            for p in preds
        ],
        "recommendations": [
            {
                "action": r.action_title,
                "priority": r.priority,
                "target": r.target_service,
                "rationale": r.rationale,
            }
            for r in recs
        ],
    }

    try:
        prov = get_llm_provider()
        comp = prov.generate_json([
            {
                "role": "system",
                "content": (
                    "You are LogPulse, an AI log intelligence advisor. Answer the user's question using ONLY "
                    "the provided analysis context. Be specific, cite evidence, and suggest next steps. "
                    "If the context doesn't contain enough information, say so clearly. "
                    "Keep your answer under 300 words. "
                    "Return JSON: {\"answer\": \"...your response here...\"}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Context:\n{json.dumps(context, default=str, indent=2)[:4000]}\n\n"
                    f"Question: {query}"
                ),
            },
        ])
        answer = (comp.parsed_json or {}).get("answer") or comp.raw_text or "No response generated."
    except Exception as exc:
        answer = f"Unable to generate response: {str(exc)[:200]}"

    return {
        "query": query,
        "answer": answer,
        "context_used": {
            "anomalies_count": len(anomalies),
            "predictions_count": len(preds),
            "recommendations_count": len(recs),
        },
    }
