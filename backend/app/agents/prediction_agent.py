"""Prediction Agent: risk scoring, time-to-failure estimation, and incident prediction from correlation groups."""
import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.llm.providers.base import BaseLLMProvider
from app.llm.providers.factory import get_llm_provider
from app.models.analysis import IncidentPrediction
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer

SEVERITY_WEIGHTS = {"critical": 1.0, "high": 0.75, "medium": 0.5, "low": 0.25}
RISK_THRESHOLDS = {"critical": 0.80, "high": 0.60, "medium": 0.35}


def run_prediction_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    analysis_run_id = state["analysis_run_id"]
    correlated = list(state.get("correlated_events") or [])
    verified = list(state.get("verified_anomalies") or [])

    trace = tracer.start_agent_execution(
        agent_name="prediction_agent",
        task_type="predict_incidents_and_failures",
        parent_task="supervisor",
        input_summary={
            "correlated_groups": len(correlated),
            "verified_anomalies": len(verified),
        },
    )
    tracer.update_run_phase("running", "incident_prediction", 90.0)

    if not verified:
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary="No anomalies available for prediction.",
        )
        return {
            "risk_predictions": [],
            "completed_tasks": ["prediction_agent"],
            "agent_trace": [ev],
        }

    anomaly_map = {a.get("anomaly_id"): a for a in verified if a.get("anomaly_id")}

    source_groups = correlated if correlated else [
        {
            "id": None,
            "group_label": "Overall system risk",
            "affected_services": list({a.get("affected_service", "unknown") for a in verified}),
            "anomaly_ids": [a.get("anomaly_id") for a in verified if a.get("anomaly_id")],
            "context_enrichment": {},
        }
    ]

    prov = provider or get_llm_provider()
    llm_calls = 0
    predictions: List[Dict[str, Any]] = []

    for group in source_groups:
        anomaly_ids = group.get("anomaly_ids", [])
        group_anomalies = [anomaly_map[aid] for aid in anomaly_ids if aid in anomaly_map]
        if not group_anomalies:
            continue

        scores = [SEVERITY_WEIGHTS.get(a.get("severity", "medium"), 0.5) for a in group_anomalies]
        anomaly_scores = [float(a.get("anomaly_score", 50.0)) / 100.0 for a in group_anomalies]
        combined = [(s + a) / 2 for s, a in zip(scores, anomaly_scores)]
        service_multiplier = 1.0 + 0.1 * len(group.get("affected_services", []))
        raw_score = min(1.0, sum(combined) / max(len(combined), 1) * service_multiplier)
        risk_level = _score_to_level(raw_score)

        metric_findings = list(state.get("metric_findings") or [])
        trend = _infer_trend(group_anomalies, metric_findings)
        ttf = _estimate_ttf(raw_score, trend)

        prediction_basis = [
            f"{a.get('title', 'anomaly')} ({a.get('severity', 'medium')} severity, "
            f"score={a.get('anomaly_score', 0):.1f})"
            for a in group_anomalies[:5]
        ]

        pred: Dict[str, Any] = {
            "title": f"Potential incident: {group['group_label']}",
            "risk_level": risk_level,
            "risk_score": round(raw_score, 3),
            "affected_services": group.get("affected_services", []),
            "prediction_basis": prediction_basis,
            "time_to_failure_estimate": ttf,
            "confidence": round(min(0.95, raw_score + 0.1), 2),
            "trend_direction": trend,
            "evidence_summary": "",
            "supporting_anomaly_ids": anomaly_ids,
            "correlated_group_id": group.get("id"),
        }

        try:
            comp = prov.generate_json([
                {
                    "role": "system",
                    "content": (
                        "You are an incident prediction engine. Write a concise 2-sentence evidence summary "
                        "explaining WHY this risk is predicted and WHAT the likely failure mode is. "
                        "Return JSON: {\"evidence_summary\": \"...\", \"time_to_failure_estimate\": \"...\"}"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "group": group["group_label"],
                            "risk_level": risk_level,
                            "risk_score": raw_score,
                            "trend": trend,
                            "top_anomalies": prediction_basis[:3],
                            "affected_services": group.get("affected_services", []),
                        },
                        default=str,
                    )[:2500],
                },
            ])
            llm_calls += 1
            raw = comp.parsed_json or {}
            if raw.get("evidence_summary"):
                pred["evidence_summary"] = str(raw["evidence_summary"])[:1000]
            if raw.get("time_to_failure_estimate") and not ttf:
                pred["time_to_failure_estimate"] = str(raw["time_to_failure_estimate"])[:128]
        except Exception:
            pred["evidence_summary"] = (
                f"Risk level {risk_level} based on {len(group_anomalies)} correlated anomalies "
                f"across {len(group.get('affected_services', []))} services."
            )

        predictions.append(pred)

    predictions.sort(key=lambda p: p["risk_score"], reverse=True)

    # Persist to DB
    db_preds: List[Tuple[IncidentPrediction, Dict[str, Any]]] = []
    for p in predictions:
        group_id = p.pop("correlated_group_id", None)
        db_pred = IncidentPrediction(
            analysis_run_id=analysis_run_id,
            correlated_group_id=group_id,
            title=p["title"],
            risk_level=p["risk_level"],
            risk_score=p["risk_score"],
            affected_services=p["affected_services"],
            prediction_basis=p["prediction_basis"],
            time_to_failure_estimate=p.get("time_to_failure_estimate"),
            confidence=p["confidence"],
            trend_direction=p["trend_direction"],
            evidence_summary=p["evidence_summary"],
            supporting_anomaly_ids=p["supporting_anomaly_ids"],
        )
        db.add(db_pred)
        db_preds.append((db_pred, p))
    db.commit()
    for db_pred, p in db_preds:
        db.refresh(db_pred)
        p["id"] = db_pred.id

    highest = predictions[0]["risk_level"] if predictions else "none"
    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=f"Generated {len(predictions)} incident predictions. Highest risk: {highest}.",
    )
    return {
        "risk_predictions": predictions,
        "completed_tasks": ["prediction_agent"],
        "llm_call_count": llm_calls,
        "agent_trace": [ev],
    }


def _score_to_level(score: float) -> str:
    if score >= RISK_THRESHOLDS["critical"]:
        return "critical"
    if score >= RISK_THRESHOLDS["high"]:
        return "high"
    if score >= RISK_THRESHOLDS["medium"]:
        return "medium"
    return "low"


def _infer_trend(anomalies: List[Dict], metric_findings: List[Dict]) -> str:
    high_count = sum(1 for a in anomalies if a.get("severity") in ("high", "critical"))
    if high_count >= len(anomalies) * 0.6:
        return "degrading"
    titles = " ".join(str(a.get("title", "")).lower() for a in anomalies)
    if "spike" in titles or "surge" in titles:
        return "spiking"
    if any(mf.get("trend") == "increasing" for mf in metric_findings):
        return "increasing"
    return "stable"


def _estimate_ttf(score: float, trend: str) -> Optional[str]:
    if trend == "degrading" and score >= 0.7:
        return "< 30 minutes (high confidence)"
    if trend == "spiking" and score >= 0.6:
        return "10–60 minutes (moderate confidence)"
    if trend == "increasing" and score >= 0.5:
        return "1–4 hours (low confidence)"
    if score >= 0.8:
        return "< 1 hour (critical risk)"
    return None
