"""One-click pipeline: uploaded log file -> parse -> Day 1 agents -> Day 2 agents.

Reuses the existing pieces unchanged:
  * the existing upload endpoint stores the file,
  * Day 1 runs through the existing ``run_analysis_task`` (its Ingestion agent parses the raw file),
  * Day 2 runs ``run_day2`` on the finished Day 1 run.
Progress is tracked in ``data/analysis/<id>/day2/pipeline_status.json`` (no new database tables).
Dispatch follows the existing pattern: Redis/RQ worker when available, else a FastAPI background task.
"""
import json
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import BackgroundTasks

from app.core.config import get_settings
from app.day2.artifacts import day1_run_dir
from app.day2.sqlite_guard import immediate_writes

DAY1_OK = ("completed", "completed_with_limitations", "requires_review")


def _status_path(analysis_run_id: str) -> Path:
    d = day1_run_dir(analysis_run_id) / "day2"
    d.mkdir(parents=True, exist_ok=True)
    return d / "pipeline_status.json"


def write_status(analysis_run_id: str, **fields: Any) -> Dict[str, Any]:
    p = _status_path(analysis_run_id)
    cur: Dict[str, Any] = {}
    if p.exists():
        try:
            cur = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            cur = {}
    cur.update(fields)
    cur["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=2, default=str), encoding="utf-8")
    tmp.replace(p)
    return cur


def read_status(analysis_run_id: str) -> Optional[Dict[str, Any]]:
    p = _status_path(analysis_run_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


@immediate_writes  # SQLite only: parallel Day 1 agents queue their writes instead of deadlocking
def run_full_pipeline(analysis_run_id: str, use_llm: bool = True) -> Dict[str, Any]:
    """Background job target: Day 1 (incl. parsing) then Day 2. Safe to run in an RQ worker."""
    from app.workers.tasks import run_analysis_task  # existing Day 1 job, unchanged

    write_status(analysis_run_id, stage="day1", started_at=datetime.now(timezone.utc).isoformat(), use_llm=use_llm)
    try:
        day1 = run_analysis_task(analysis_run_id)
    except Exception as exc:
        write_status(analysis_run_id, stage="failed", failed_in="day1", error=str(exc)[:1000])
        return {"status": "failed", "error": str(exc)}

    if day1.get("status") not in DAY1_OK or not (day1_run_dir(analysis_run_id) / "day1_summary.json").exists():
        write_status(analysis_run_id, stage="failed", failed_in="day1", error=f"Day 1 ended with status '{day1.get('status')}'.")
        return {"status": "failed", "day1": day1}

    write_status(analysis_run_id, stage="day2", day1_status=day1.get("status"))
    try:
        from app.day2.workflow import run_day2

        summary = run_day2(analysis_run_id, use_llm=use_llm)
    except Exception as exc:
        write_status(
            analysis_run_id, stage="failed", failed_in="day2", error=str(exc)[:1000], trace=traceback.format_exc()[-2000:]
        )
        return {"status": "failed", "error": str(exc)}

    write_status(
        analysis_run_id,
        stage="done",
        finished_at=datetime.now(timezone.utc).isoformat(),
        headline=summary.get("headline"),
    )
    return {"status": "done", "headline": summary.get("headline")}


def dispatch_pipeline(analysis_run_id: str, use_llm: bool, background_tasks: Optional[BackgroundTasks]) -> str:
    """Same dispatch policy as the existing Day 1 queue helper (RQ if Redis is up, else background task)."""
    settings = get_settings()
    mode = settings.task_execution_mode.lower()
    write_status(analysis_run_id, stage="queued")
    if mode in ("rq", "auto"):
        try:
            import redis
            from rq import Queue

            conn = redis.from_url(settings.redis_url, socket_connect_timeout=1.0)
            conn.ping()
            Queue(settings.rq_queue_name, connection=conn).enqueue(
                run_full_pipeline, analysis_run_id, use_llm, job_timeout="60m"
            )
            return "rq"
        except Exception:
            if mode == "rq" or not settings.allow_local_bg_fallback:
                raise
    if background_tasks is not None and mode != "inline":
        background_tasks.add_task(run_full_pipeline, analysis_run_id, use_llm)
        return "background_tasks"
    run_full_pipeline(analysis_run_id, use_llm)
    return "inline"
