"""RQ worker task entrypoints."""
from typing import Optional

from app.db.session import get_session_factory
from app.orchestration.execution import execute_analysis_run
from app.services.ingestion.pipeline import execute_processing_job


def run_processing_job(
    job_id: str,
    manual_parser_version_id: Optional[str] = None,
    force_rediscover: bool = False,
) -> dict:
    """RQ job target executed in isolated worker process."""
    session_factory = get_session_factory()
    with session_factory() as db:
        job = execute_processing_job(
            db=db,
            job_id=job_id,
            manual_parser_version_id=manual_parser_version_id,
            force_rediscover=force_rediscover,
        )
        return {
            "job_id": job.id,
            "status": job.status,
            "parsed_records": job.parsed_records,
            "rejected_records": job.rejected_records,
        }


def run_analysis_task(analysis_run_id: str) -> dict:
    """RQ job target executing Day 1 LangGraph multi-agent analysis."""
    session_factory = get_session_factory()
    with session_factory() as db:
        run = execute_analysis_run(db=db, analysis_run_id=analysis_run_id)
        return {
            "analysis_run_id": run.id,
            "status": run.status,
            "verified_anomalies": run.verified_anomalies,
            "unresolved_findings": run.unresolved_findings,
        }
