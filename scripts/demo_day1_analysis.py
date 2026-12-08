#!/usr/bin/env python3
"""Day 1 Multi-Agent Log Intelligence & Early Anomaly Detection CLI demo.

Usage:
    # Run Day 1 Multi-Agent analysis directly on extracted OpenStack CSV (52,311 rows):
    python3 scripts/demo_day1_analysis.py --csv processed/openstack.csv --dataset openstack --run-id openstack_52k

    # Or run full ingestion + Day 1 Multi-Agent analysis on a raw log file:
    python3 scripts/demo_day1_analysis.py --input raw/openstack_normal1.log --run-id openstack_raw_demo
"""
import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path

from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.core.security import safe_join, sanitize_filename
from app.db.base import Base
from app.db.session import get_engine, get_session_factory
from app.models.analysis import AnalysisRun, AnomalyFinding, Day1Report
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.orchestration.execution import execute_analysis_run
from app.services.parser_registry.seed import seed_registry


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=None, help="Existing extracted canonical CSV path")
    parser.add_argument("--input", type=Path, default=None, help="Raw log file path")
    parser.add_argument("--dataset", default="openstack", help="Dataset identifier")
    parser.add_argument("--run-id", default="day1_demo", help="Analysis run label")
    parser.add_argument("--windows", default="60,300", help="Comma-separated window sizes in seconds")
    parser.add_argument("--no-llm", action="store_true", help="Disable LLM planning/classification calls")
    args = parser.parse_args()

    if not args.csv and not args.input:
        parser.error("Provide either --csv or --input")

    settings = get_settings()
    settings.ensure_data_dirs()
    Base.metadata.create_all(bind=get_engine())
    session_factory = get_session_factory()
    window_sizes = [int(x.strip()) for x in args.windows.split(",") if x.strip()]

    with session_factory() as db:
        seed_registry(db)
        file_id = str(uuid.uuid4())
        job_id = None

        if args.csv:
            csv_src = args.csv.resolve()
            if not csv_src.exists():
                raise FileNotFoundError(f"CSV file not found: {csv_src}")
            dest_csv = safe_join(settings.processed_dir, f"{file_id}_{csv_src.name}")
            dest_csv.write_bytes(csv_src.read_bytes())
            uf = UploadedFile(
                id=file_id,
                original_filename=csv_src.name,
                stored_path=str(dest_csv),
                file_size=dest_csv.stat().st_size,
                file_hash=hashlib.sha256(dest_csv.read_bytes()).hexdigest(),
                detected_format=args.dataset,
            )
            db.add(uf)
            db.flush()
            job = ProcessingJob(
                uploaded_file_id=uf.id,
                run_id=args.run_id,
                status="completed",
                current_stage="completed",
                progress=100.0,
                output_csv_path=str(dest_csv),
            )
            db.add(job)
            db.flush()
            job_id = job.id
        else:
            raw_src = args.input.resolve()
            if not raw_src.exists():
                raise FileNotFoundError(f"Input file not found: {raw_src}")
            safe_name = sanitize_filename(raw_src.name)
            stored_path = safe_join(settings.raw_dir, f"{file_id}_{safe_name}")
            raw_bytes = raw_src.read_bytes()
            stored_path.write_bytes(raw_bytes)
            uf = UploadedFile(
                id=file_id,
                original_filename=safe_name,
                stored_path=str(stored_path),
                file_size=len(raw_bytes),
                file_hash=hashlib.sha256(raw_bytes).hexdigest(),
            )
            db.add(uf)
            db.flush()

        run = AnalysisRun(
            processing_job_id=job_id,
            uploaded_file_id=file_id,
            dataset=args.dataset,
            run_id=args.run_id,
            status="queued",
            config={
                "window_seconds": window_sizes,
                "use_llm_classification": not args.no_llm,
                "use_llm_planning": not args.no_llm,
                "enable_isolation_forest": True,
                "enable_sequence_analysis": True,
                "max_reinvestigations": 2,
            },
        )
        db.add(run)
        db.commit()

        finished = execute_analysis_run(db, run.id)
        findings = db.scalars(
            select(AnomalyFinding)
            .where(AnomalyFinding.analysis_run_id == finished.id)
            .order_by(AnomalyFinding.anomaly_score.desc())
        ).all()
        rep = db.scalar(select(Day1Report).where(Day1Report.analysis_run_id == finished.id))

        output = {
            "analysis_run_id": finished.id,
            "status": finished.status,
            "duration_seconds": (
                round((finished.completed_at - finished.started_at).total_seconds(), 2)
                if finished.started_at and finished.completed_at
                else None
            ),
            "verified_anomalies": finished.verified_anomalies,
            "unresolved_findings": finished.unresolved_findings,
            "tool_call_count": finished.tool_call_count,
            "llm_call_count": finished.llm_call_count,
            "artifact_paths": finished.artifact_paths,
            "top_anomalies": [
                {
                    "anomaly_id": f.anomaly_id,
                    "severity": f.severity,
                    "score": f.anomaly_score,
                    "service": f.affected_service,
                    "title": f.title,
                    "window_start": f.window_start,
                    "window_end": f.window_end,
                    "detected_by": f.detected_by,
                    "validation_status": f.validation_status,
                    "supporting_log_ids": f.supporting_log_ids[:5],
                    "metrics": f.metrics[:2],
                }
                for f in findings[:8]
            ],
            "executive_summary": rep.summary_payload.get("executive_summary") if rep else None,
        }
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
