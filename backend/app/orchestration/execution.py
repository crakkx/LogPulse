"""Orchestration execution entrypoint driving LangGraph StateGraph for an AnalysisRun."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider
from app.models.analysis import AnalysisRun
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob
from app.orchestration.graph import build_analysis_graph
from app.orchestration.state import AnalysisState
from app.services.feature_engineering.selection import profile_available_metrics
from app.services.observability.tracer import publish_analysis_event


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def execute_analysis_run(
    db: Session,
    analysis_run_id: str,
    provider_override: Optional[BaseLLMProvider] = None,
) -> AnalysisRun:
    """Execute the complete LangGraph multi-agent workflow for a queued AnalysisRun."""
    settings = get_settings()
    settings.ensure_data_dirs()

    run = db.scalar(select(AnalysisRun).where(AnalysisRun.id == analysis_run_id))
    if run is None:
        raise ValueError(f"AnalysisRun '{analysis_run_id}' not found")

    run.status = "running"
    run.current_phase = "initializing"
    run.progress = 5.0
    run.started_at = _utcnow()
    db.commit()

    # Check if an already-parsed CSV artifact exists via processing_job_id
    parsed_ref = ""
    profile_ref = ""
    schema_profile: Dict[str, Any] = {}
    dataset_id = run.dataset

    if run.processing_job_id:
        job = db.scalar(
            select(ProcessingJob)
            .options(selectinload(ProcessingJob.parser_version).selectinload(ParserVersion.log_format))
            .where(ProcessingJob.id == run.processing_job_id)
        )
        if job and job.output_csv_path and Path(job.output_csv_path).exists():
            parsed_ref = job.output_csv_path
            profile_ref = job.profile_json_path or ""
            if job.parser_version and job.parser_version.log_format:
                dataset_id = job.parser_version.log_format.name
                run.dataset = dataset_id
            schema_profile = profile_available_metrics(Path(parsed_ref), db)

    initial_state: AnalysisState = {
        "analysis_run_id": run.id,
        "job_id": run.processing_job_id or "",
        "uploaded_file_id": run.uploaded_file_id or "",
        "dataset_id": dataset_id,
        "run_id": run.run_id,
        "baseline_run_id": run.baseline_run_id or "",
        "parsed_artifact_ref": parsed_ref,
        "dataset_profile_ref": profile_ref,
        "schema_profile": schema_profile,
        "config": run.config or {},
        "event_findings": [],
        "metric_findings": [],
        "limitations": [],
        "skipped_methods": [],
        "evidence_refs": [],
        "validation_results": [],
        "reinvestigation_requests": [],
        "completed_tasks": ["ingestion"] if parsed_ref else [],
        "agent_trace": [],
        "retry_counts": {},
        "iteration_count": 0,
        "tool_call_count": 0,
        "llm_call_count": 0,
        "artifact_paths": {"parsed_logs_csv": parsed_ref} if parsed_ref else {},
    }

    try:
        graph = build_analysis_graph(provider=provider_override)
        final_state = graph.invoke(
            initial_state,
            config={
                "configurable": {"thread_id": run.id},
                "recursion_limit": max(20, settings.max_agent_iterations * 3),
            },
        )

        db.refresh(run)
        run.dataset = str(final_state.get("dataset_id") or run.dataset)
        run.processing_job_id = final_state.get("job_id") or run.processing_job_id
        run.schema_profile = final_state.get("schema_profile") or run.schema_profile
        run.analysis_plan = final_state.get("analysis_plan") or run.analysis_plan
        run.artifact_paths = final_state.get("artifact_paths") or run.artifact_paths
        verified = final_state.get("verified_anomalies") or []
        unresolved = final_state.get("unresolved_findings") or []
        run.verified_anomalies = len(verified)
        run.unresolved_findings = len(unresolved)
        run.total_anomalies = len(verified) + len(unresolved)
        run.llm_call_count = int(final_state.get("llm_call_count") or 0)
        run.status = str(final_state.get("status") or "completed")
        if final_state.get("error_message"):
            run.error_message = str(final_state["error_message"])
        run.current_phase = run.status
        run.progress = 100.0
        run.completed_at = _utcnow()
        db.commit()
        db.refresh(run)

        publish_analysis_event(
            run.id,
            {
                "type": "run_completed",
                "analysis_run_id": run.id,
                "status": run.status,
                "verified_anomalies": run.verified_anomalies,
                "unresolved_findings": run.unresolved_findings,
            },
        )
        return run

    except Exception as exc:
        db.refresh(run)
        run.status = "failed"
        run.current_phase = "failed"
        run.error_message = str(exc)
        run.completed_at = _utcnow()
        db.commit()
        publish_analysis_event(
            run.id,
            {
                "type": "run_failed",
                "analysis_run_id": run.id,
                "status": "failed",
                "error_message": str(exc),
            },
        )
        return run
