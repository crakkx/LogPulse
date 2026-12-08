#!/usr/bin/env python3
"""Local end-to-end LogPulse pipeline demonstration (real LLM or built-in formats).

Usage:
    # Built-in format (zero LLM calls):
    python3 scripts/demo_pipeline.py --input raw/openstack_normal1.log --run-id openstack_demo

    # Unseen custom format (uses configured MISTRAL_API_KEY / LLM_PROVIDER in .env):
    python3 scripts/demo_pipeline.py --input backend/tests/fixtures/custom_app_sample.log --run-id custom_1
    # Re-upload / re-run same format -> reuses stored parser with 0 LLM calls:
    python3 scripts/demo_pipeline.py --input backend/tests/fixtures/custom_app_second.log --run-id custom_2
"""
import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.core.security import safe_join, sanitize_filename
from app.db.base import Base
from app.db.session import get_engine, get_session_factory
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.services.ingestion.pipeline import execute_processing_job
from app.services.parser_registry.seed import seed_registry


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Path to raw log file")
    parser.add_argument("--run-id", default=None, help="Run identifier")
    args = parser.parse_args()

    src = args.input.resolve()
    if not src.exists():
        raise FileNotFoundError(f"Input file not found: {src}")

    settings = get_settings()
    settings.ensure_data_dirs()
    Base.metadata.create_all(bind=get_engine())
    session_factory = get_session_factory()

    with session_factory() as db:
        seed_registry(db)

        file_id = str(uuid.uuid4())
        safe_name = sanitize_filename(src.name)
        stored_path = safe_join(settings.raw_dir, f"{file_id}_{safe_name}")
        raw_bytes = src.read_bytes()
        stored_path.write_bytes(raw_bytes)
        file_hash = hashlib.sha256(raw_bytes).hexdigest()

        uf = UploadedFile(
            id=file_id,
            original_filename=safe_name,
            stored_path=str(stored_path),
            file_size=len(raw_bytes),
            file_hash=file_hash,
        )
        db.add(uf)
        db.flush()

        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id=args.run_id or src.stem,
            status="queued",
            current_stage="queued",
        )
        db.add(job)
        db.commit()

        result_job = execute_processing_job(db=db, job_id=job.id)
        db.refresh(uf)
        summary = {
            "job_id": result_job.id,
            "status": result_job.status,
            "detected_format": uf.detected_format,
            "parser_reused": result_job.parser_reused,
            "llm_invocation_count": result_job.llm_invocation_count,
            "total_records": result_job.total_records,
            "parsed_records": result_job.parsed_records,
            "rejected_records": result_job.rejected_records,
            "parsing_success_rate": result_job.parsing_success_rate,
            "format_drift_detected": result_job.format_drift_detected,
            "output_csv_path": result_job.output_csv_path,
            "exploration_report_path": result_job.exploration_report_path,
            "error_message": result_job.error_message,
        }
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
