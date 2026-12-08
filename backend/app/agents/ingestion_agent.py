"""Ingestion Intelligence Agent node wrapping existing adaptive ingestion & DuckDB profiling."""
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.llm.providers.base import BaseLLMProvider
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer
from app.tools.ingestion_tools import IngestionToolkit


def run_ingestion_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    trace = tracer.start_agent_execution(
        agent_name="ingestion",
        task_type="ingest_and_profile",
        parent_task="supervisor",
        input_summary={
            "job_id": state.get("job_id"),
            "uploaded_file_id": state.get("uploaded_file_id"),
        },
    )
    toolkit = IngestionToolkit(db=db, tracer=tracer, trace_id=trace.id, provider=provider)

    try:
        res = toolkit.run_adaptive_ingestion(
            uploaded_file_id=str(state.get("uploaded_file_id") or ""),
            run_id=str(state.get("run_id") or "analysis_run"),
            existing_job_id=state.get("job_id") or None,
        )
        job = res["job"]
        if job.status == "failed" or not job.output_csv_path:
            summary = f"Ingestion failed: {job.error_message or 'Unknown ingestion error'}"
            ev = tracer.finish_agent_execution(trace, status="failed", decision_summary=summary)
            return {
                "ingestion_result": {"status": "failed", "error": job.error_message},
                "status": "failed",
                "error_message": job.error_message or "Ingestion failed",
                "completed_tasks": ["ingestion"],
                "agent_trace": [ev],
            }

        csv_path = Path(job.output_csv_path)
        profile = toolkit.profile_dataset(csv_path)
        dataset_name = job.parser_version.log_format.name if (job.parser_version and job.parser_version.log_format) else state.get("dataset_id", "unknown")

        summary = (
            f"{'Reused existing parsed CSV' if res['reused_existing_artifact'] else 'Extracted raw log file'} "
            f"for format '{dataset_name}': {job.parsed_records} parsed, {job.rejected_records} rejected."
        )
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=summary,
            findings_produced=1,
            output_summary={"dataset": dataset_name, "parsed_records": job.parsed_records},
        )
        return {
            "job_id": job.id,
            "dataset_id": dataset_name,
            "parsed_artifact_ref": str(csv_path),
            "dataset_profile_ref": str(job.profile_json_path or ""),
            "schema_profile": profile,
            "ingestion_result": {
                "status": job.status,
                "job_id": job.id,
                "dataset": dataset_name,
                "parsed_records": job.parsed_records,
                "rejected_records": job.rejected_records,
                "reused_existing_artifact": res["reused_existing_artifact"],
                "llm_calls": job.llm_invocation_count,
            },
            "artifact_paths": {"parsed_logs_csv": str(csv_path)},
            "completed_tasks": ["ingestion"],
            "llm_call_count": int(job.llm_invocation_count or 0),
            "agent_trace": [ev],
        }
    except Exception as exc:
        ev = tracer.finish_agent_execution(trace, status="failed", decision_summary=str(exc))
        return {
            "ingestion_result": {"status": "failed", "error": str(exc)},
            "status": "failed",
            "error_message": str(exc),
            "completed_tasks": ["ingestion"],
            "agent_trace": [ev],
        }
