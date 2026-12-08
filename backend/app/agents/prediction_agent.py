"""Prediction Agent node: strictly causal forecasting, backtesting, abstention, and heuristic risk scoring."""
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import safe_commit
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider
from app.models.analysis_day2 import (
    MetricForecastRecord,
    PredictionRecord,
    PredictionRunRecord,
    RiskAssessmentRecord,
)
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer
from app.tools.prediction_tools import PredictionToolkit


def persist_predictions(
    db: Session,
    analysis_run_id: str,
    cutoff_timestamp: Optional[str],
    horizons_minutes: List[int],
    supervised_info: Dict[str, Any],
    predictions: List[Dict[str, Any]],
    risk_assessments: List[Dict[str, Any]],
    data_sufficiency_status: str,
    limitations: List[str],
) -> None:
    for tbl in (PredictionRunRecord, PredictionRecord, RiskAssessmentRecord):
        prior = db.scalars(select(tbl).where(tbl.analysis_run_id == analysis_run_id)).all()
        for p in prior:
            db.delete(p)
    db.flush()

    models_used = sorted({p.get("model_used", "") for p in predictions if p.get("model_used")})
    db.add(
        PredictionRunRecord(
            analysis_run_id=analysis_run_id,
            cutoff_timestamp=cutoff_timestamp,
            horizon_minutes=horizons_minutes,
            selected_model=", ".join(models_used) if models_used else "abstained",
            data_sufficiency_status=data_sufficiency_status,
            backtest_summary={
                "models_used": models_used,
                "services_assessed": len(risk_assessments),
            },
            supervised_status=supervised_info.get("supervised_status", "skipped"),
            supervised_reason=supervised_info.get("reason", ""),
            limitations=limitations,
        )
    )

    for ra in risk_assessments:
        db.add(
            RiskAssessmentRecord(
                analysis_run_id=analysis_run_id,
                service=ra["service"],
                cutoff_timestamp=cutoff_timestamp,
                score_type="heuristic_risk",
                composite_risk_score=float(ra.get("composite_risk_score") or 0.0),
                risk_level=ra.get("risk_level", "low"),
                component_scores=ra.get("component_scores") or {},
                abstained=bool(ra.get("abstained")),
                abstain_reason=ra.get("abstain_reason"),
                limitations=ra.get("limitations") or [],
            )
        )

    for pred in predictions:
        pr = PredictionRecord(
            analysis_run_id=analysis_run_id,
            prediction_id=pred["prediction_id"],
            prediction_timestamp=pred.get("prediction_timestamp"),
            cutoff_timestamp=pred.get("cutoff_timestamp"),
            affected_service=pred["affected_service"],
            prediction_type=pred["prediction_type"],
            predicted_issue=pred["predicted_issue"],
            forecast_horizon_minutes=int(pred.get("forecast_horizon_minutes") or 5),
            risk_level=pred["risk_level"],
            risk_score=float(pred.get("risk_score") or 0.0),
            score_type="heuristic_risk",
            forecast_metrics=pred.get("forecast_metrics") or [],
            precursor_signals=pred.get("precursor_signals") or [],
            supporting_anomaly_ids=pred.get("supporting_anomaly_ids") or [],
            supporting_log_ids=pred.get("supporting_log_ids") or [],
            model_used=pred.get("model_used", "abstained"),
            confidence_rationale=pred.get("confidence_rationale", ""),
            limitations=pred.get("limitations") or [],
            validation_status=pred.get("validation_status", "pending"),
            replay_actual_outcome=pred.get("replay_actual_outcome"),
        )
        db.add(pr)
        db.flush()

        for fc in pred.get("forecast_metrics") or []:
            db.add(
                MetricForecastRecord(
                    prediction_record_id=pr.id,
                    analysis_run_id=analysis_run_id,
                    service=fc["service"],
                    metric_name=fc["metric_name"],
                    model_name=fc["model_name"],
                    window_seconds=int(fc["window_seconds"]),
                    history_points=fc.get("history_points") or [],
                    forecast_points=fc.get("forecast_points") or [],
                    threshold_value=fc.get("threshold_value"),
                    predicted_breach_timestamp=fc.get("predicted_breach_timestamp"),
                    backtest_mae=fc.get("backtest_mae"),
                    backtest_rmse=fc.get("backtest_rmse"),
                )
            )
    safe_commit(db)


def run_prediction_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    analysis_run_id = state["analysis_run_id"]
    run_dir = settings.analysis_dir / analysis_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    cutoff_ts = state.get("cutoff_timestamp") or None

    decision = state.get("supervisor_decision") or {}
    is_reinvestigation = decision.get("action") == "reinvestigate"
    attempt_num = int((state.get("retry_counts") or {}).get("prediction", 0)) + 1

    trace = tracer.start_agent_execution(
        agent_name="prediction",
        task_type="reinvestigate_predictions" if is_reinvestigation else "forecast_and_assess_risk",
        parent_task="supervisor",
        parallel_group=None if is_reinvestigation else "day2_correlate_predict",
        attempt_number=attempt_num,
        input_summary={"cutoff_timestamp": cutoff_ts, "is_reinvestigation": is_reinvestigation},
    )

    toolkit = PredictionToolkit(tracer=tracer, trace_id=trace.id, cutoff_timestamp=cutoff_ts)
    features_path = Path(state.get("window_features_ref") or (run_dir / "window_features.parquet"))
    enriched_path = Path(state.get("enriched_logs_ref") or (run_dir / "enriched_logs.parquet"))
    baselines_path = Path(state.get("baselines_ref") or (run_dir / "baselines.json"))
    baselines_payload = (
        json.loads(baselines_path.read_text(encoding="utf-8"))
        if baselines_path.exists()
        else {"baselines": {}}
    )
    horizons = [
        int(h)
        for h in ((state.get("config") or {}).get("forecast_horizons_minutes") or settings.parsed_forecast_horizons)
    ]

    # Reinvestigation repair path (e.g., fix type if ongoing failure or recalculate risk_score)
    if is_reinvestigation and state.get("predictions"):
        repaired_preds: List[Dict[str, Any]] = []
        for p in list(state.get("predictions") or []):
            p_copy = {**p, "score_type": "heuristic_risk", "validation_status": "pending"}
            fcs = p_copy.get("forecast_metrics") or []
            if any(fc.get("already_breaching") for fc in fcs) and not any(
                fc.get("predicted_breach_timestamp") for fc in fcs
            ):
                p_copy["prediction_type"] = "ongoing_incident_excluded"
            repaired_preds.append(p_copy)
        persist_predictions(
            db,
            analysis_run_id,
            cutoff_ts,
            horizons,
            {"supervised_status": "skipped", "reason": "Reinvestigation pass"},
            repaired_preds,
            list(state.get("risk_assessments") or []),
            "revalidated",
            list((state.get("prediction_summary") or {}).get("limitations") or []),
        )
        pred_json = run_dir / "predictions.json"
        pred_json.write_text(json.dumps({"predictions": repaired_preds}, indent=2), encoding="utf-8")
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=f"Prediction reinvestigation sanitized {len(repaired_preds)} prediction record(s).",
            findings_produced=len(repaired_preds),
        )
        return {
            "predictions": repaired_preds,
            "_needs_day2_revalidation": True,
            "completed_tasks": ["prediction"],
            "agent_trace": [ev],
        }

    # Pick finest available window granularity <= 60s for forecasting, or smallest available
    all_rows = toolkit.get_window_features(features_path)
    if not all_rows:
        abstain_lim = "No causal time-window feature rows available; abstaining from incident prediction."
        persist_predictions(
            db,
            analysis_run_id,
            cutoff_ts,
            horizons,
            {"supervised_status": "skipped", "reason": abstain_lim},
            [],
            [],
            "insufficient",
            [abstain_lim],
        )
        ev = tracer.finish_agent_execution(
            trace, status="completed", decision_summary=abstain_lim, findings_produced=0
        )
        return {
            "predictions": [],
            "risk_assessments": [],
            "prediction_summary": {"status": "abstained", "limitations": [abstain_lim]},
            "limitations": [abstain_lim],
            "completed_tasks": ["prediction"],
            "agent_trace": [ev],
        }

    available_wins = sorted({int(r["window_seconds"]) for r in all_rows})
    chosen_win = min(available_wins, key=lambda w: abs(w - 60))
    win_rows = [r for r in all_rows if int(r["window_seconds"]) == chosen_win]

    avail_info = toolkit.inspect_history_availability(win_rows)
    supervised_info = avail_info["supervised_feasibility"]
    incidents = toolkit.get_correlated_incidents(list(state.get("incident_groups") or []))
    verified_anoms = list(state.get("verified_anomalies") or [])

    by_service: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in win_rows:
        by_service[str(r["service"])].append(r)

    predictions: List[Dict[str, Any]] = []
    risk_assessments: List[Dict[str, Any]] = []
    limitations: List[str] = [supervised_info["reason"]] if supervised_info.get("supervised_status") == "skipped" else []

    pred_idx = 1
    for svc in sorted(by_service.keys()):
        s_rows = sorted(by_service[svc], key=lambda x: int(x["window_start_epoch"]))
        tf = toolkit.calculate_metric_trends(svc, s_rows)
        precursors = toolkit.identify_precursor_patterns(enriched_path, svc)
        svc_anoms = [a for a in verified_anoms if a.get("affected_service") == svc]

        b_key = f"{svc}::{chosen_win}"
        b_stats_map = (baselines_payload.get("baselines") or {}).get(b_key, {}).get("feature_stats", {})

        service_forecasts: List[Dict[str, Any]] = []
        for metric_name in sorted(tf.get("metrics", {}).keys()):
            fc = toolkit.forecast_metric(
                service=svc,
                metric_name=metric_name,
                service_rows=s_rows,
                window_seconds=chosen_win,
                horizons_minutes=horizons,
                baseline_stats=b_stats_map.get(metric_name),
            )
            if fc is not None:
                toolkit.compare_forecasting_models(fc)
                toolkit.estimate_threshold_crossing(fc)
                service_forecasts.append(fc)

        ra = toolkit.calculate_risk_score(
            service=svc,
            temporal_features=tf,
            forecasts=service_forecasts,
            service_anomalies=svc_anoms,
            correlated_incidents=incidents,
            precursor_signals=precursors,
        )
        risk_assessments.append(ra)
        for l in ra.get("limitations") or []:
            if l not in limitations:
                limitations.append(l)

        ev_ids = toolkit.get_prediction_evidence(s_rows, precursors, svc_anoms)
        anom_ids = [a["anomaly_id"] for a in svc_anoms][:8]
        pred_ts = cutoff_ts or tf.get("latest_window_end") or ""

        if ra["abstained"]:
            pred_type = "abstained"
            issue = f"Prediction abstained for {svc} due to insufficient historical depth ({tf['window_count']} windows)."
            best_horizon = horizons[0] if horizons else 5
            model_used = "abstained"
            rationale = ra.get("abstain_reason") or "Insufficient data."
        else:
            future_breach = [fc for fc in service_forecasts if fc.get("predicted_breach_timestamp")]
            already_breach = [fc for fc in service_forecasts if fc.get("already_breaching")]
            if future_breach:
                pred_type = "forecast_threshold_breach"
                top_fc = future_breach[0]
                issue = (
                    f"Projected {top_fc['metric_name']} threshold breach in {svc} "
                    f"(current={top_fc['current_value']}, threshold={top_fc['threshold_value']})"
                )
                first_b = next(
                    (pt["horizon_minutes"] for pt in top_fc["forecast_points"] if pt.get("breaches_threshold")),
                    horizons[0] if horizons else 5,
                )
                best_horizon = int(first_b)
                model_used = top_fc["model_name"]
                rationale = (
                    f"Backtest-selected {model_used} projects upward crossing of {top_fc['metric_name']} "
                    f"(MAE={top_fc['backtest_mae']}, RMSE={top_fc['backtest_rmse']}); "
                    f"risk_score={ra['composite_risk_score']}/100 ({ra['risk_level']} heuristic risk)."
                )
            elif already_breach and ra["risk_level"] in ("high", "medium"):
                pred_type = "ongoing_incident_excluded"
                top_fc = already_breach[0]
                issue = (
                    f"Ongoing threshold breach in {svc} ({top_fc['metric_name']}={top_fc['current_value']} >= "
                    f"{top_fc['threshold_value']}); excluded from future-breach claims."
                )
                best_horizon = horizons[0] if horizons else 5
                model_used = top_fc["model_name"]
                rationale = (
                    f"{svc} is already above operational threshold at {pred_ts}; not classified as a proactive future prediction."
                )
            elif ra["composite_risk_score"] >= 35.0 or precursors:
                pred_type = "emerging_risk"
                model_used = service_forecasts[0]["model_name"] if service_forecasts else "ewma_trend"
                best_horizon = horizons[1] if len(horizons) > 1 else (horizons[0] if horizons else 5)
                issue = f"Elevated operational risk trend in {svc} ({ra['risk_level']} heuristic risk)"
                rationale = (
                    f"Composite heuristic risk {ra['composite_risk_score']}/100 driven by component signals "
                    f"(no immediate forecast breach crossing observed at cutoff)."
                )
            else:
                continue  # Low benign baseline telemetry -> do not emit noisy predictions

        predictions.append(
            {
                "prediction_id": f"PRED-{pred_idx:03d}",
                "prediction_timestamp": pred_ts,
                "cutoff_timestamp": cutoff_ts,
                "affected_service": svc,
                "prediction_type": pred_type,
                "predicted_issue": issue,
                "forecast_horizon_minutes": best_horizon,
                "risk_level": ra["risk_level"],
                "risk_score": ra["composite_risk_score"],
                "score_type": "heuristic_risk",
                "forecast_metrics": service_forecasts,
                "precursor_signals": precursors,
                "supporting_anomaly_ids": anom_ids,
                "supporting_log_ids": ev_ids,
                "model_used": model_used,
                "confidence_rationale": rationale,
                "limitations": ra.get("limitations") or [],
                "validation_status": "pending",
            }
        )
        pred_idx += 1

    # Always emit explicit abstention record if all services abstained so user sees why
    if not predictions and risk_assessments and all(r["abstained"] for r in risk_assessments):
        r0 = risk_assessments[0]
        predictions.append(
            {
                "prediction_id": "PRED-001",
                "prediction_timestamp": cutoff_ts or "",
                "cutoff_timestamp": cutoff_ts,
                "affected_service": r0["service"],
                "prediction_type": "abstained",
                "predicted_issue": "Insufficient longitudinal history for reliable forecasting; agent abstained.",
                "forecast_horizon_minutes": horizons[0] if horizons else 5,
                "risk_level": "abstained",
                "risk_score": 0.0,
                "score_type": "heuristic_risk",
                "forecast_metrics": [],
                "precursor_signals": [],
                "supporting_anomaly_ids": [],
                "supporting_log_ids": [],
                "model_used": "abstained",
                "confidence_rationale": r0.get("abstain_reason") or "Insufficient chronological windows.",
                "limitations": r0.get("limitations") or [],
                "validation_status": "pending",
            }
        )

    # Optional bounded LLM rationale refinement (strictly prohibited from changing numbers/scores/predictions)
    llm_calls_inc = 0
    llm_model_used: Optional[str] = None
    total_tok: Optional[int] = None
    use_llm = bool((state.get("config") or {}).get("use_llm_classification", True))
    if use_llm and predictions:
        try:
            prov = provider or get_llm_provider()
            compact = [
                {
                    "prediction_id": p["prediction_id"],
                    "service": p["affected_service"],
                    "type": p["prediction_type"],
                    "risk_level": p["risk_level"],
                    "heuristic_score": p["risk_score"],
                    "issue": p["predicted_issue"],
                    "model": p["model_used"],
                }
                for p in predictions[:5]
            ]
            comp = prov.generate_json(
                [
                    {
                        "role": "system",
                        "content": (
                            "You are LogPulse Prediction Agent. Summarize the prediction rationale concisely without modifying any numbers "
                            "or calling heuristic_score a probability of failure. Explicitly separate ongoing failures from future breaches. "
                            "Return JSON: {\"summaries\": [{\"prediction_id\": \"...\", \"confidence_rationale\": \"...\"}]}"
                        ),
                    },
                    {"role": "user", "content": json.dumps(compact)},
                ]
            )
            llm_calls_inc = 1
            llm_model_used = f"{comp.provider}/{comp.model}"
            total_tok = comp.total_tokens
            by_pid = {
                str(x.get("prediction_id")): str(x.get("confidence_rationale") or "")
                for x in (comp.parsed_json.get("summaries") or [])
                if isinstance(x, dict)
            }
            for p in predictions:
                if by_pid.get(p["prediction_id"]):
                    p["confidence_rationale"] = by_pid[p["prediction_id"]][:500]
        except (LLMProviderError, Exception):
            pass

    data_suff = (
        "sufficient"
        if any(not r["abstained"] for r in risk_assessments)
        else "insufficient"
    )
    persist_predictions(
        db=db,
        analysis_run_id=analysis_run_id,
        cutoff_timestamp=cutoff_ts,
        horizons_minutes=horizons,
        supervised_info=supervised_info,
        predictions=predictions,
        risk_assessments=risk_assessments,
        data_sufficiency_status=data_suff,
        limitations=limitations,
    )

    pred_json_path = run_dir / "predictions.json"
    pred_export = {
        "analysis_run_id": analysis_run_id,
        "cutoff_timestamp": cutoff_ts,
        "data_sufficiency_status": data_suff,
        "supervised_feasibility": supervised_info,
        "risk_assessments": risk_assessments,
        "predictions": predictions,
        "limitations": limitations,
    }
    pred_json_path.write_text(json.dumps(pred_export, indent=2), encoding="utf-8")

    summary = (
        f"Assessed risk across {len(risk_assessments)} service(s); produced {len(predictions)} "
        f"prediction/assessment item(s) (supervised={supervised_info['supervised_status']})."
    )
    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=summary,
        findings_produced=len(predictions),
        llm_model=llm_model_used,
        total_tokens=total_tok,
        output_summary={"predictions": len(predictions), "data_sufficiency": data_suff},
    )

    return {
        "predictions": predictions,
        "risk_assessments": risk_assessments,
        "prediction_summary": {
            "data_sufficiency_status": data_suff,
            "supervised_feasibility": supervised_info,
            "predictions_count": len(predictions),
            "limitations": limitations,
        },
        "limitations": limitations,
        "artifact_paths": {"predictions_json": str(pred_json_path)},
        "completed_tasks": ["prediction"],
        "llm_call_count": llm_calls_inc,
        "agent_trace": [ev],
    }
