"""Metric Intelligence Agent: adaptive feature selection, window aggregation, baselines, statistical & Isolation Forest."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import safe_commit
from app.llm.providers.base import BaseLLMProvider
from app.models.analysis import (
    AnalysisRun,
    BaselineVersionRecord,
    DetectorModelRecord,
    DetectorRunRecord,
    FeatureDefinitionRecord,
)
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer
from app.tools.metric_tools import MetricIntelligenceToolkit


def run_metric_intelligence_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    analysis_run_id = state["analysis_run_id"]
    run_dir = settings.analysis_dir / analysis_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    decision = state.get("supervisor_decision") or {}
    is_reinvestigation = decision.get("action") == "reinvestigate"
    attempt_num = int((state.get("retry_counts") or {}).get("metric_intelligence", 0)) + 1

    trace = tracer.start_agent_execution(
        agent_name="metric_intelligence",
        task_type="reinvestigate_metrics" if is_reinvestigation else "numerical_anomaly_detection",
        parent_task="supervisor",
        parallel_group=None if is_reinvestigation else "day1_specialists",
        attempt_number=attempt_num,
        input_summary={
            "dataset": state.get("dataset_id"),
            "is_reinvestigation": is_reinvestigation,
            "task": decision.get("reinvestigation_task"),
        },
    )

    toolkit = MetricIntelligenceToolkit(db=db, tracer=tracer, trace_id=trace.id, provider=provider)
    csv_path = Path(state["parsed_artifact_ref"])
    enriched_path = Path(state.get("enriched_logs_ref") or (run_dir / "enriched_logs.parquet"))
    # If running concurrently with log_analysis before enriched_logs.parquet exists, read directly from CSV via minimal enrichment
    if not enriched_path.exists():
        from app.services.event_intelligence.template_mining import mine_templates_chronological

        # Use deterministic lightweight copy for parallel window aggregation without racing log_analysis output
        metric_enriched_tmp = run_dir / "metric_input_enriched.parquet"
        mine_templates_chronological(
            csv_path=csv_path,
            enriched_parquet_path=metric_enriched_tmp,
            templates_json_path=run_dir / "metric_tmp_templates.json",
        )
        enriched_source = metric_enriched_tmp
    else:
        enriched_source = enriched_path

    # Targeted reinvestigation branch: fetch supporting log evidence for metric windows
    if is_reinvestigation and state.get("window_features_ref"):
        updated_metrics: List[Dict[str, Any]] = []
        ev_rows_total: List[Dict[str, Any]] = []
        for mf in list(state.get("metric_findings") or []):
            if not mf.get("supporting_log_ids") and mf.get("service"):
                rows = toolkit.retrieve_metric_evidence(
                    enriched_source,
                    mf["service"],
                    mf.get("window_start"),
                    mf.get("window_end"),
                )
                ev_rows_total.extend(rows)
                mf = {**mf, "supporting_log_ids": [r["log_id"] for r in rows[:5]]}
            updated_metrics.append(mf)
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=f"Metric reinvestigation attached {len(ev_rows_total)} supporting evidence rows.",
            findings_produced=len(updated_metrics),
        )
        return {
            "metric_findings": updated_metrics,
            "evidence_refs": ev_rows_total,
            "_needs_revalidation": True,
            "agent_trace": [ev],
        }

    schema_profile = state.get("schema_profile") or {}
    toolkit.inspect_schema(schema_profile)
    prof = toolkit.profile_metrics(csv_path)

    win_candidates = (state.get("analysis_plan") or {}).get("window_candidates_seconds") or settings.parsed_window_sizes
    use_llm = bool((state.get("config") or {}).get("use_llm_classification", True))
    plan, plan_llm_calls = toolkit.select_features(prof, window_candidates=win_candidates, use_llm=use_llm)

    # Persist selected FeatureDefinitionRecord rows
    for spec in plan.selected_features:
        db.add(
            FeatureDefinitionRecord(
                analysis_run_id=analysis_run_id,
                feature_name=spec.feature_name,
                source_field=spec.source_field,
                aggregation=spec.aggregation,
                unit=spec.unit,
                rationale=spec.rationale,
                selected_by="metric_intelligence",
                availability_pct=100.0,
            )
        )
    safe_commit(db)

    dyn_metric_names = [
        k
        for k, v in (prof.get("dynamic_metrics") or {}).items()
        if not v.get("is_allocation_accounting")
    ]

    features_parquet_path = run_dir / "window_features.parquet"
    win_res = toolkit.generate_window_features(
        enriched_parquet_path=enriched_source,
        features_parquet_path=features_parquet_path,
        window_sizes=plan.window_seconds,
        dynamic_metric_names=dyn_metric_names,
    )

    # Check if an explicit healthy baseline_run_id exists
    external_ref_parquet: Optional[Path] = None
    if state.get("baseline_run_id"):
        ref_run = db.scalar(
            select(AnalysisRun).where(
                AnalysisRun.run_id == state["baseline_run_id"],
                AnalysisRun.id != analysis_run_id,
            )
        )
        if ref_run and (ref_run.artifact_paths or {}).get("window_features_parquet"):
            cand_p = Path(ref_run.artifact_paths["window_features_parquet"])
            if cand_p.exists():
                external_ref_parquet = cand_p

    baselines_json_path = run_dir / "baselines.json"
    baselines_payload = toolkit.build_baseline(
        features_parquet_path=features_parquet_path,
        baselines_json_path=baselines_json_path,
        dynamic_metric_names=dyn_metric_names,
        external_reference_parquet_path=external_ref_parquet,
    )

    limitations: List[str] = []
    skipped_methods: List[Dict[str, str]] = []
    for b_key, b_info in baselines_payload.get("baselines", {}).items():
        db.add(
            BaselineVersionRecord(
                analysis_run_id=analysis_run_id,
                dataset=str(state.get("dataset_id") or "unknown"),
                service=b_info["service"],
                window_seconds=b_info["window_seconds"],
                reference_type=b_info["reference_type"],
                reference_period_start=b_info.get("reference_period_start"),
                reference_period_end=b_info.get("reference_period_end"),
                window_count=b_info["window_count"],
                feature_stats=b_info["feature_stats"],
                limitations=b_info["limitations"],
            )
        )
        for lim in b_info.get("limitations") or []:
            if lim not in limitations:
                limitations.append(lim)
    safe_commit(db)

    # Run statistical + trend + critical single event detectors on primary (largest) window size
    primary_win = max(plan.window_seconds) if plan.window_seconds else 60
    stat_res = toolkit.detect_statistical_anomalies(
        features_parquet_path=features_parquet_path,
        enriched_parquet_path=enriched_source,
        baselines_payload=baselines_payload,
        dynamic_metric_names=dyn_metric_names,
        primary_window_seconds=primary_win,
    )

    findings: List[Dict[str, Any]] = []
    findings.extend(stat_res["statistical_findings"])
    findings.extend(stat_res["trend_findings"])
    findings.extend(stat_res["critical_single_findings"])
    detectors_executed: List[str] = ["statistical_detector", "trend_detector", "critical_event_guard"]

    # Record detector run
    db.add(
        DetectorRunRecord(
            analysis_run_id=analysis_run_id,
            detector_type="statistical_and_trends",
            service="all",
            window_seconds=primary_win,
            windows_evaluated=stat_res["windows_evaluated"],
            anomalies_flagged=len(findings),
            summary={"statistical": len(stat_res["statistical_findings"]), "trends": len(stat_res["trend_findings"])},
        )
    )

    # Run Isolation Forest per service when enabled
    iforest_summary: Dict[str, Any] = {}
    if (state.get("config") or {}).get("enable_isolation_forest", True):
        if_res = toolkit.train_and_run_isolation_forest(
            features_parquet_path=features_parquet_path,
            baselines_payload=baselines_payload,
            models_dir=run_dir / "models",
            window_seconds=primary_win,
            external_reference_parquet_path=external_ref_parquet,
        )
        findings.extend(if_res["findings"])
        iforest_summary = {
            "trained_models": if_res["trained_models"],
            "skipped_services": if_res["skipped_services"],
            "scored_windows": if_res["scored_windows"],
        }
        if if_res["trained_models"]:
            detectors_executed.append("isolation_forest")
        for m in if_res["trained_models"]:
            db.add(
                DetectorModelRecord(
                    analysis_run_id=analysis_run_id,
                    dataset=m["dataset"],
                    service=m["service"],
                    detector_type="isolation_forest",
                    model_path=m["model_path"],
                    feature_names=m["feature_names"],
                    training_window_count=m["training_window_count"],
                    random_seed=m["random_seed"],
                    threshold=m["threshold"],
                    training_period=m["training_period"],
                )
            )
            db.add(
                DetectorRunRecord(
                    analysis_run_id=analysis_run_id,
                    detector_type="isolation_forest",
                    service=m["service"],
                    window_seconds=if_res["window_seconds"],
                    windows_evaluated=len([w for w in if_res["scored_windows"] if w["service"] == m["service"]]),
                    anomalies_flagged=len([f for f in if_res["findings"] if f["service"] == m["service"]]),
                    summary={"threshold": m["threshold"], "features": m["feature_names"]},
                )
            )
        for sk in if_res["skipped_services"]:
            skipped_methods.append({"method": f"isolation_forest ({sk['service']})", "reason": sk["reason"]})
            limitations.append(f"Isolation Forest skipped for {sk['service']}: {sk['reason']}")

    detector_results_path = run_dir / "detector_results.json"
    detector_results_path.write_text(
        json.dumps(
            {
                "primary_window_seconds": primary_win,
                "feature_plan": plan.model_dump(),
                "statistical": stat_res,
                "isolation_forest": iforest_summary,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    safe_commit(db)

    summary = (
        f"Engineered {win_res['windows_created']} time windows across {len(win_res['services'])} services "
        f"(windows={plan.window_seconds}s); generated {len(findings)} metric/ML anomaly signals."
    )
    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=summary,
        findings_produced=len(findings),
        output_summary={"windows": win_res["windows_created"], "findings": len(findings)},
    )

    return {
        "window_features_ref": str(features_parquet_path),
        "baselines_ref": str(baselines_json_path),
        "metric_findings": findings,
        "metric_summary": {
            "windows_created": win_res["windows_created"],
            "primary_window_seconds": primary_win,
            "feature_plan": plan.model_dump(),
            "detectors_executed": detectors_executed,
            "isolation_forest_scored_windows": iforest_summary.get("scored_windows", []),
        },
        "limitations": limitations,
        "skipped_methods": skipped_methods,
        "artifact_paths": {
            "window_features_parquet": str(features_parquet_path),
            "baselines_json": str(baselines_json_path),
            "detector_results_json": str(detector_results_path),
        },
        "completed_tasks": ["metric_intelligence"],
        "llm_call_count": plan_llm_calls,
        "agent_trace": [ev],
    }
