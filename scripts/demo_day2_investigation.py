#!/usr/bin/env python3
"""End-to-end Day 2 Investigation CLI runner (Unified Day 1 -> Day 2 or Replay over OpenStack / CSV)."""
import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.db.base import Base
from app.db.compat import ensure_day2_schema
from app.db.session import get_engine, get_session_factory
from app.models.analysis import AnalysisRun
from app.models.processing_job import ProcessingJob
from app.models.uploaded_file import UploadedFile
from app.orchestration.execution import execute_analysis_run
from app.services.parser_registry.seed import seed_registry


def main() -> int:
    parser = argparse.ArgumentParser(description="Run LogPulse Unified Day 1 + Day 2 Multi-Agent Investigation.")
    parser.add_argument("--csv", required=True, help="Path to extracted canonical CSV")
    parser.add_argument("--dataset", default="openstack", help="Dataset/format name")
    parser.add_argument("--run-id", default="openstack_day2", help="Run identifier")
    parser.add_argument("--cutoff", default=None, help="Optional ISO cutoff timestamp for historical replay")
    parser.add_argument("--windows", default="60,300", help="Comma-separated window sizes in seconds")
    parser.add_argument("--no-llm", action="store_true", help="Disable LLM calls for deterministic offline execution")
    args = parser.parse_args()

    csv_path = Path(args.csv).resolve()
    if not csv_path.exists():
        print(f"CSV file not found: {csv_path}", file=sys.stderr)
        return 1

    settings = get_settings()
    settings.ensure_data_dirs()
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    ensure_day2_schema(engine)

    win_sizes = [int(x.strip()) for x in args.windows.split(",") if x.strip().isdigit()] or [60, 300]

    with get_session_factory()() as db:
        seed_registry(db)
        uf = UploadedFile(
            original_filename=csv_path.name,
            stored_path=str(csv_path),
            file_size=csv_path.stat().st_size,
            file_hash=f"cli_{args.run_id}",
            detected_format=args.dataset,
        )
        db.add(uf)
        db.flush()

        job = ProcessingJob(
            uploaded_file_id=uf.id,
            run_id=args.run_id,
            status="completed",
            output_csv_path=str(csv_path),
        )
        db.add(job)
        db.flush()

        run = AnalysisRun(
            processing_job_id=job.id,
            uploaded_file_id=uf.id,
            dataset=args.dataset,
            run_id=args.run_id,
            investigation_mode="replay" if args.cutoff else "day2",
            cutoff_timestamp=args.cutoff,
            status="queued",
            config={
                "window_seconds": win_sizes,
                "enable_day2": True,
                "use_llm_classification": not args.no_llm,
                "enable_isolation_forest": True,
                "enable_sequence_analysis": True,
                "max_reinvestigations": 2,
                "forecast_horizons_minutes": [1, 5, 10, 15],
            },
        )
        db.add(run)
        db.commit()

        finished = execute_analysis_run(db, run.id)
        out = {
            "analysis_run_id": finished.id,
            "dataset": finished.dataset,
            "run_id": finished.run_id,
            "investigation_mode": finished.investigation_mode,
            "cutoff_timestamp": finished.cutoff_timestamp,
            "status": finished.status,
            "verified_anomalies": finished.verified_anomalies,
            "correlated_incidents": finished.correlated_incidents,
            "predicted_risks": finished.predicted_risks,
            "recommendations_count": finished.recommendations_count,
            "tool_call_count": finished.tool_call_count,
            "llm_call_count": finished.llm_call_count,
            "final_report_json": (finished.artifact_paths or {}).get("final_report_json"),
            "final_report_md": (finished.artifact_paths or {}).get("final_report_md"),
        }
        print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
