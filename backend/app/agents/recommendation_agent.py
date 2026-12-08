"""Recommendation Agent: LLM-powered actionable remediation from incident predictions."""
import json
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.llm.providers.base import BaseLLMProvider
from app.llm.providers.factory import get_llm_provider
from app.models.analysis import RemediationRecommendation
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer

PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def run_recommendation_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    analysis_run_id = state["analysis_run_id"]
    predictions = list(state.get("risk_predictions") or [])

    trace = tracer.start_agent_execution(
        agent_name="recommendation_agent",
        task_type="generate_remediation_recommendations",
        parent_task="supervisor",
        input_summary={"predictions": len(predictions)},
    )
    tracer.update_run_phase("running", "generating_recommendations", 95.0)

    if not predictions:
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary="No predictions to generate recommendations for.",
        )
        return {
            "recommendations": [],
            "completed_tasks": ["recommendation_agent"],
            "agent_trace": [ev],
        }

    prov = provider or get_llm_provider()
    llm_calls = 0
    recommendations: List[Dict[str, Any]] = []

    for pred in predictions[:5]:
        try:
            comp = prov.generate_json([
                {
                    "role": "system",
                    "content": (
                        "You are a site reliability engineering advisor. Given an incident prediction, "
                        "generate 2-3 concrete, actionable remediation steps. Each step must be specific: "
                        "which service, what action, why it helps. "
                        "Return JSON: {\"recommendations\": [{\"action_title\": \"...\", "
                        "\"action_description\": \"...\", "
                        "\"action_type\": \"restart|scale|investigate|alert|rollback|config_change\", "
                        "\"priority\": \"critical|high|medium|low\", \"target_service\": \"...\", "
                        "\"rationale\": \"...\", \"expected_impact\": \"...\"}]}"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "incident": pred.get("title"),
                            "risk_level": pred.get("risk_level"),
                            "affected_services": pred.get("affected_services"),
                            "evidence": pred.get("evidence_summary"),
                            "prediction_basis": pred.get("prediction_basis", [])[:5],
                            "time_to_failure": pred.get("time_to_failure_estimate"),
                        },
                        default=str,
                    )[:3000],
                },
            ])
            llm_calls += 1
            recs = (comp.parsed_json or {}).get("recommendations", [])
        except Exception:
            recs = [_fallback_rec(pred)]

        for r in recs[:3]:
            recommendations.append({
                "action_title": str(r.get("action_title", ""))[:512],
                "action_description": str(r.get("action_description", ""))[:2000],
                "action_type": str(r.get("action_type", "investigate"))[:64],
                "priority": str(r.get("priority", pred.get("risk_level", "medium")))[:16],
                "target_service": (
                    str(r.get("target_service", ""))[:256] if r.get("target_service") else None
                ),
                "rationale": str(r.get("rationale", ""))[:2000],
                "expected_impact": str(r.get("expected_impact", ""))[:2000],
                "confidence": pred.get("confidence", 0.5),
                "evidence_refs": pred.get("supporting_anomaly_ids", [])[:10],
                "prediction_id": pred.get("id"),
            })

    recommendations.sort(key=lambda r: PRIORITY_ORDER.get(r.get("priority", "medium"), 2))

    for rec in recommendations:
        prediction_id = rec.pop("prediction_id", None)
        db_rec = RemediationRecommendation(
            analysis_run_id=analysis_run_id,
            prediction_id=prediction_id,
            action_title=rec["action_title"],
            action_description=rec["action_description"],
            action_type=rec["action_type"],
            priority=rec["priority"],
            target_service=rec.get("target_service"),
            rationale=rec["rationale"],
            expected_impact=rec["expected_impact"],
            confidence=rec["confidence"],
            evidence_refs=rec["evidence_refs"],
        )
        db.add(db_rec)
    db.commit()

    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=(
            f"Generated {len(recommendations)} actionable recommendations "
            f"for {len(predictions)} incident predictions."
        ),
    )
    return {
        "recommendations": recommendations,
        "completed_tasks": ["recommendation_agent"],
        "llm_call_count": llm_calls,
        "day2_status": "completed",
        "status": "completed",
        "agent_trace": [ev],
    }


def _fallback_rec(pred: Dict[str, Any]) -> Dict[str, Any]:
    services = pred.get("affected_services") or ["unknown"]
    return {
        "action_title": f"Investigate anomalies in {', '.join(services[:2])}",
        "action_description": (
            f"Review the {pred.get('risk_level')} risk incident: {pred.get('title')}. "
            "Check logs and metrics for the affected services."
        ),
        "action_type": "investigate",
        "priority": pred.get("risk_level", "medium"),
        "target_service": services[0],
        "rationale": pred.get("evidence_summary", ""),
        "expected_impact": "Identify root cause and prevent escalation.",
    }
