"""Orchestration execution entrypoint driving LangGraph StateGraph for Day 1, Day 2, and Replay AnalysisRuns."""
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider
from app.models.analysis import AnalysisRun, AnomalyEvidence, AnomalyFinding, Day1Report
from app.models.analysis_day2 import FinalReportRecord, PredictionRecord
from app.models.parser_version import ParserVersion
from app.models.processing_job import ProcessingJob
from app.orchestration.graph import build_analysis_graph
from app.orchestration.state import AnalysisState
from app.services.feature_engineering.selection import profile_available_metrics
from app.services.observability.tracer import publish_analysis_event
from app.services.prediction.replay import evaluate_replay_outcomes


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _materialize_cutoff_csv(full_csv_path: Path, cutoff_csv_path: Path, cutoff_timestamp: str) -> None:
    """Create a strictly cutoff-isolated CSV artifact so replay agents/tools never see future rows."""
    cutoff_csv_path.parent.mkdir(parents=True, exist_ok=True)
    src = str(full_csv_path).replace("'", "''")
    dst = str(cutoff_csv_path).replace("'", "''")
    con = duckdb.connect(database=":memory:")
    con.execute(
        f"COPY (SELECT * FROM read_csv_auto('{src}', all_varchar=true) "
        "WHERE COALESCE(timestamp, '') = '' OR timestamp <= ?) "
        f"TO '{dst}' (HEADER, DELIMITER ',')",
        [cutoff_timestamp],
    )
    con.close()


def execute_analysis_run(
    db: Session,
    analysis_run_id: str,
    provider_override: Optional[BaseLLMProvider] = None,
) -> AnalysisRun:
    """Execute unified Day 1 + Day 2 LangGraph workflow with artifact reuse & leak-free replay."""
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

    run_dir = settings.analysis_dir / run.id
    run_dir.mkdir(parents=True, exist_ok=True)
    cutoff_ts = (run.cutoff_timestamp or "").strip() or None

    parsed_ref = ""
    full_parsed_csv_for_replay: Optional[Path] = None
    profile_ref = ""
    schema_profile: Dict[str, Any] = {}
    dataset_id = run.dataset

    # Reusable Day 1 artifacts (only allowed when NOT doing historical timestamp replay)
    reused_completed: List[str] = []
    reused_verified_anoms: List[Dict[str, Any]] = []
    reused_artifacts: Dict[str, str] = {}
    extra_state_refs: Dict[str, Any] = {}

    source_run: Optional[AnalysisRun] = None
    if run.source_analysis_run_id:
        source_run = db.scalar(select(AnalysisRun).where(AnalysisRun.id == run.source_analysis_run_id))
        if source_run:
            dataset_id = source_run.dataset
            run.dataset = dataset_id
            if not run.processing_job_id and source_run.processing_job_id:
                run.processing_job_id = source_run.processing_job_id
            if not run.uploaded_file_id and source_run.uploaded_file_id:
                run.uploaded_file_id = source_run.uploaded_file_id
            src_csv = (source_run.artifact_paths or {}).get("parsed_logs_csv")
            if src_csv and Path(src_csv).exists():
                parsed_ref = src_csv

    if not parsed_ref and run.processing_job_id:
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

    if cutoff_ts and parsed_ref and Path(parsed_ref).exists():
        # Strict Replay Mode: slice CSV to <= cutoff_ts and never expose full CSV or source Day 1 futures
        full_parsed_csv_for_replay = Path(parsed_ref)
        cutoff_csv = run_dir / "cutoff_parsed_logs.csv"
        _materialize_cutoff_csv(full_parsed_csv_for_replay, cutoff_csv, cutoff_ts)
        parsed_ref = str(cutoff_csv)
        schema_profile = profile_available_metrics(cutoff_csv, db)
        reused_artifacts = {"parsed_logs_csv": parsed_ref}
        reused_completed = ["ingestion"]
    else:
        if (
            source_run
            and source_run.status in ("completed", "completed_with_limitations")
            and not cutoff_ts
            and parsed_ref
        ):
            src_paths = dict(source_run.artifact_paths or {})
            if (
                src_paths.get("enriched_logs_parquet")
                and Path(src_paths["enriched_logs_parquet"]).exists()
                and src_paths.get("window_features_parquet")
                and Path(src_paths["window_features_parquet"]).exists()
            ):
                schema_profile = dict(source_run.schema_profile or {}) or profile_available_metrics(Path(parsed_ref), db)
                reused_artifacts = src_paths
                profile_ref = src_paths.get("dataset_profile_ref") or ""
                src_anoms = db.scalars(
                    select(AnomalyFinding)
                    .options(selectinload(AnomalyFinding.evidences))
                    .where(
                        AnomalyFinding.analysis_run_id == source_run.id,
                        AnomalyFinding.validation_status == "verified",
                    )
                    .order_by(AnomalyFinding.anomaly_score.desc())
                ).all()
                for sa_obj in src_anoms:
                    af = AnomalyFinding(
                        analysis_run_id=run.id,
                        anomaly_id=sa_obj.anomaly_id,
                        dataset=sa_obj.dataset,
                        run_id=run.run_id,
                        title=sa_obj.title,
                        anomaly_type=sa_obj.anomaly_type,
                        affected_service=sa_obj.affected_service,
                        affected_component=sa_obj.affected_component,
                        window_start=sa_obj.window_start,
                        window_end=sa_obj.window_end,
                        severity=sa_obj.severity,
                        anomaly_score=sa_obj.anomaly_score,
                        detected_by=sa_obj.detected_by,
                        metrics=sa_obj.metrics,
                        supporting_log_ids=sa_obj.supporting_log_ids,
                        evidence_summary=sa_obj.evidence_summary,
                        early_warning_signal=sa_obj.early_warning_signal,
                        validation_status="verified",
                        limitations=sa_obj.limitations,
                        raw_candidate=sa_obj.raw_candidate,
                    )
                    db.add(af)
                    db.flush()
                    for ev_row in sa_obj.evidences:
                        db.add(
                            AnomalyEvidence(
                                anomaly_finding_id=af.id,
                                log_id=ev_row.log_id,
                                source_file=ev_row.source_file,
                                line_number=ev_row.line_number,
                                timestamp=ev_row.timestamp,
                                service=ev_row.service,
                                component=ev_row.component,
                                level=ev_row.level,
                                raw_log=ev_row.raw_log,
                            )
                        )
                    reused_verified_anoms.append(
                        dict(sa_obj.raw_candidate or {})
                        | {
                            "anomaly_id": sa_obj.anomaly_id,
                            "dataset": sa_obj.dataset,
                            "run_id": run.run_id,
                            "title": sa_obj.title,
                            "anomaly_type": sa_obj.anomaly_type,
                            "affected_service": sa_obj.affected_service,
                            "affected_component": sa_obj.affected_component,
                            "window_start": sa_obj.window_start,
                            "window_end": sa_obj.window_end,
                            "severity": sa_obj.severity,
                            "anomaly_score": sa_obj.anomaly_score,
                            "detected_by": sa_obj.detected_by,
                            "metrics": sa_obj.metrics,
                            "supporting_log_ids": sa_obj.supporting_log_ids,
                            "evidence_summary": sa_obj.evidence_summary,
                            "validation_status": "verified",
                        }
                    )
                src_rep = db.scalar(select(Day1Report).where(Day1Report.analysis_run_id == source_run.id))
                if src_rep:
                    db.add(
                        Day1Report(
                            analysis_run_id=run.id,
                            summary_json_path=src_rep.summary_json_path,
                            summary_md_path=src_rep.summary_md_path,
                            executive_summary=src_rep.executive_summary,
                            summary_payload={**(src_rep.summary_payload or {}), "analysis_run_id": run.id},
                        )
                    )
                db.commit()
                reused_completed = ["ingestion", "log_analysis", "metric_intelligence", "evidence_insight"]
                extra_state_refs = {
                    "enriched_logs_ref": src_paths.get("enriched_logs_parquet", ""),
                    "window_features_ref": src_paths.get("window_features_parquet", ""),
                    "baselines_ref": src_paths.get("baselines_json", ""),
                    "templates_ref": src_paths.get("event_templates_json", ""),
                    "classifications_ref": src_paths.get("event_classifications_json", ""),
                    "embeddings_ref": src_paths.get("embeddings_npz", ""),
                    "day1_findings_ref": src_paths.get("anomalies_json", ""),
                    "final_report": (src_rep.summary_payload if src_rep else {}),
                }
        if not schema_profile and parsed_ref:
            schema_profile = profile_available_metrics(Path(parsed_ref), db)
            reused_completed = ["ingestion"]
            reused_artifacts = {"parsed_logs_csv": parsed_ref}

    initial_state: AnalysisState = {
        "analysis_run_id": run.id,
        "source_analysis_run_id": run.source_analysis_run_id or "",
        "job_id": run.processing_job_id or "",
        "uploaded_file_id": run.uploaded_file_id or "",
        "dataset_id": dataset_id,
        "run_id": run.run_id,
        "baseline_run_id": run.baseline_run_id or "",
        "investigation_mode": run.investigation_mode or "day1",
        "cutoff_timestamp": cutoff_ts or "",
        "parsed_artifact_ref": parsed_ref,
        "dataset_profile_ref": profile_ref,
        "schema_profile": schema_profile,
        "config": run.config or {},
        "event_findings": [],
        "metric_findings": [],
        "verified_anomalies": reused_verified_anoms,
        "incident_groups": [],
        "correlation_graph_refs": [],
        "predictions": [],
        "risk_assessments": [],
        "recommendations": [],
        "limitations": [],
        "skipped_methods": [],
        "evidence_refs": [],
        "validation_results": [],
        "day2_validation_results": [],
        "reinvestigation_requests": [],
        "completed_tasks": reused_completed,
        "agent_trace": [],
        "retry_counts": {},
        "iteration_count": 0,
        "tool_call_count": 0,
        "llm_call_count": 0,
        "artifact_paths": reused_artifacts,
        **extra_state_refs,
    }

    try:
        graph = build_analysis_graph(provider=provider_override)
        final_state = graph.invoke(
            initial_state,
            config={
                "configurable": {"thread_id": run.id},
                "recursion_limit": max(24, settings.max_agent_iterations * 3),
            },
        )

        # Post-prediction replay evaluation (strictly AFTER predictions & reports are finalized!)
        final_preds = list(final_state.get("predictions") or [])
        if cutoff_ts and full_parsed_csv_for_replay and full_parsed_csv_for_replay.exists() and final_preds:
            evaluated_preds = evaluate_replay_outcomes(
                full_csv_path=full_parsed_csv_for_replay,
                cutoff_timestamp=cutoff_ts,
                predictions=final_preds,
            )
            by_pid = {p["prediction_id"]: p.get("replay_actual_outcome") for p in evaluated_preds}
            for pr_row in db.scalars(select(PredictionRecord).where(PredictionRecord.analysis_run_id == run.id)).all():
                if pr_row.prediction_id in by_pid:
                    pr_row.replay_actual_outcome = by_pid[pr_row.prediction_id]
            fr_row = db.scalar(select(FinalReportRecord).where(FinalReportRecord.analysis_run_id == run.id))
            if fr_row and isinstance(fr_row.summary_payload, dict):
                replay_eval = {
                    "cutoff_timestamp": cutoff_ts,
                    "evaluated_predictions": len(evaluated_preds),
                    "outcomes": [
                        {
                            "prediction_id": p["prediction_id"],
                            "service": p["affected_service"],
                            "prediction_type": p["prediction_type"],
                            "risk_level": p["risk_level"],
                            "outcome": p.get("replay_actual_outcome"),
                        }
                        for p in evaluated_preds
                    ],
                }
                updated_payload = {
                    **fr_row.summary_payload,
                    "predictions": evaluated_preds,
                    "replay_evaluation": replay_eval,
                }
                fr_row.summary_payload = updated_payload
                if fr_row.summary_json_path and Path(fr_row.summary_json_path).exists():
                    Path(fr_row.summary_json_path).write_text(json.dumps(updated_payload, indent=2), encoding="utf-8")
            db.commit()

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
        run.correlated_incidents = len(final_state.get("incident_groups") or [])
        run.predicted_risks = len(
            [
                p
                for p in (final_state.get("predictions") or [])
                if p.get("prediction_type") in ("forecast_threshold_breach", "emerging_risk")
                and p.get("risk_level") in ("high", "medium")
            ]
        )
        run.recommendations_count = len(final_state.get("recommendations") or [])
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
                "correlated_incidents": run.correlated_incidents,
                "predicted_risks": run.predicted_risks,
                "recommendations_count": run.recommendations_count,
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
