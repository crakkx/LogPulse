"""Recommendation Agent node: evidence-grounded diagnostic & approval-gated mitigation actions."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider
from app.llm.sanitizer import redact_sensitive_line
from app.models.analysis_day2 import RecommendationRecord
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer
from app.tools.recommendation_tools import RecommendationToolkit


def persist_recommendations(
    db: Session,
    analysis_run_id: str,
    recommendations: List[Dict[str, Any]],
) -> None:
    prior = db.scalars(
        select(RecommendationRecord).where(RecommendationRecord.analysis_run_id == analysis_run_id)
    ).all()
    for p in prior:
        db.delete(p)
    db.flush()

    for rec in recommendations:
        db.add(
            RecommendationRecord(
                analysis_run_id=analysis_run_id,
                recommendation_id=rec["recommendation_id"],
                incident_id=rec.get("incident_id"),
                prediction_id=rec.get("prediction_id"),
                anomaly_id=rec.get("anomaly_id"),
                priority=rec["priority"],
                action_type=rec["action_type"],
                action=rec["action"],
                justification=rec.get("justification", ""),
                expected_impact=rec.get("expected_impact", "unknown"),
                preconditions=rec.get("preconditions") or [],
                verification_steps=rec.get("verification_steps") or [],
                possible_risks=rec.get("possible_risks") or [],
                requires_human_approval=bool(rec.get("requires_human_approval", False)),
                supporting_log_ids=rec.get("supporting_log_ids") or [],
                supporting_prediction_ids=rec.get("supporting_prediction_ids") or [],
                knowledge_source=rec.get("knowledge_source", "generic_troubleshooting_playbook"),
                confidence_rationale=rec.get("confidence_rationale", ""),
                limitations=rec.get("limitations") or [],
                validation_status=rec.get("validation_status", "pending"),
            )
        )
    db.commit()


def run_recommendation_agent(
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
    attempt_num = int((state.get("retry_counts") or {}).get("recommendation", 0)) + 1

    trace = tracer.start_agent_execution(
        agent_name="recommendation",
        task_type="reinvestigate_recommendations" if is_reinvestigation else "generate_actionable_recommendations",
        parent_task="supervisor",
        attempt_number=attempt_num,
        input_summary={
            "incidents": len(state.get("incident_groups") or []),
            "predictions": len(state.get("predictions") or []),
            "is_reinvestigation": is_reinvestigation,
        },
    )

    toolkit = RecommendationToolkit(
        db=db,
        tracer=tracer,
        trace_id=trace.id,
        analysis_run_id=analysis_run_id,
        cutoff_timestamp=cutoff_ts,
    )
    enriched_path = Path(state.get("enriched_logs_ref") or (run_dir / "enriched_logs.parquet"))

    # Targeted reinvestigation branch: ensure preconditions, approval flags, and valid evidence links
    if is_reinvestigation and state.get("recommendations"):
        repaired: List[Dict[str, Any]] = []
        for rec in list(state.get("recommendations") or []):
            r_copy = {**rec, "validation_status": "pending"}
            if not r_copy.get("preconditions"):
                r_copy["preconditions"] = ["Verify current service status & active requests prior to action."]
            if not r_copy.get("verification_steps"):
                r_copy["verification_steps"] = ["Confirm error rate and alert status clear after action."]
            if r_copy.get("action_type") == "mitigation":
                r_copy["requires_human_approval"] = True
            # Strip fabricated recovery ETA numbers if ever injected
            if "minutes to recover" in r_copy.get("expected_impact", "").lower():
                r_copy["expected_impact"] = "unknown recovery duration (infrastructure topology unavailable)"
            repaired.append(r_copy)
        persist_recommendations(db, analysis_run_id, repaired)
        rec_json_path = run_dir / "recommendations.json"
        rec_json_path.write_text(json.dumps({"recommendations": repaired}, indent=2), encoding="utf-8")
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=f"Recommendation reinvestigation hardened preconditions/approvals on {len(repaired)} recommendation(s).",
            findings_produced=len(repaired),
        )
        return {
            "recommendations": repaired,
            "_needs_day2_revalidation": True,
            "completed_tasks": ["recommendation"],
            "agent_trace": [ev],
        }

    incidents = toolkit.get_incident_details(list(state.get("incident_groups") or []))
    predictions = toolkit.get_prediction_details(list(state.get("predictions") or []))
    verified_anoms = toolkit.get_verified_evidence(state.get("verified_anomalies"))

    active_preds = [
        p
        for p in predictions
        if p.get("prediction_type") in ("forecast_threshold_breach", "emerging_risk")
        and p.get("risk_level") in ("high", "medium")
    ]

    if not incidents and not active_preds and not verified_anoms:
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary="No ongoing incidents or elevated risks; skipped forced recommendations.",
            findings_produced=0,
        )
        return {
            "recommendations": [],
            "recommendation_summary": {"count": 0, "skipped_reason": "No incidents or elevated predictions"},
            "completed_tasks": ["recommendation"],
            "agent_trace": [ev],
        }

    recommendations: List[Dict[str, Any]] = []
    rec_idx = 1

    def _build_actions_for_target(
        target_svc: str,
        query_text: str,
        priority: str,
        inc_id: Optional[str],
        pred_id: Optional[str],
        anom_id: Optional[str],
        log_ids: List[str],
    ) -> None:
        nonlocal rec_idx
        kb_hits = toolkit.search_troubleshooting_knowledge(query_text, top_k=1)
        if not kb_hits:
            return
        kb = kb_hits[0]
        terms = [w for w in query_text.replace("_", " ").split() if len(w) >= 4][:4]
        hist = toolkit.search_similar_historical_events(enriched_path, target_svc, terms)
        hist_outcome = toolkit.inspect_historical_outcomes(hist)
        preconds = toolkit.check_action_preconditions(kb, target_svc)

        # 1. Always emit low-risk DIAGNOSTIC recommendation first
        diag_steps = kb.get("diagnostic_steps") or ["Inspect detailed service error logs and downstream dependencies."]
        diag_risk = toolkit.assess_action_risk(diag_steps[0], "diagnostic", {**kb, "requires_human_approval": False})
        combined_logs = list(dict.fromkeys([*log_ids, *(hist.get("sample_log_ids") or [])]))[:8]

        recommendations.append(
            {
                "recommendation_id": f"REC-{rec_idx:03d}",
                "incident_id": inc_id,
                "prediction_id": pred_id,
                "anomaly_id": anom_id,
                "priority": priority,
                "action_type": "diagnostic",
                "action": diag_steps[0],
                "justification": (
                    f"Matched playbook '{kb['failure_category']}' ({kb['kb_id']}) from observed signals in {target_svc}. "
                    + (hist_outcome["notes"][-1] if hist_outcome.get("notes") else "")
                ),
                "expected_impact": f"{kb['expected_impact']} Recovery time remains unknown without live service runbooks.",
                "preconditions": preconds,
                "verification_steps": list(kb.get("verification_steps") or []),
                "possible_risks": diag_risk["possible_risks"],
                "requires_human_approval": False,
                "supporting_log_ids": combined_logs,
                "supporting_prediction_ids": [pred_id] if pred_id else [],
                "knowledge_source": f"generic_troubleshooting_playbook ({kb['kb_id']})",
                "confidence_rationale": (
                    f"Grounded in {len(combined_logs)} verified log record(s) and KB category '{kb['failure_category']}'. "
                    "No company-specific runbook or infrastructure topology is assumed."
                ),
                "limitations": [
                    "Generic troubleshooting guidance; no organization-specific runbook available.",
                    "Expected recovery duration and cost impact are unknown.",
                ],
                "validation_status": "pending",
            }
        )
        rec_idx += 1

        # 2. Emit human-approval-gated MITIGATION recommendation for high/critical issues or predicted breaches
        if priority in ("critical", "high") and kb.get("candidate_mitigation_actions"):
            mit_action = kb["candidate_mitigation_actions"][0]
            mit_risk = toolkit.assess_action_risk(mit_action, "mitigation", kb)
            recommendations.append(
                {
                    "recommendation_id": f"REC-{rec_idx:03d}",
                    "incident_id": inc_id,
                    "prediction_id": pred_id,
                    "anomaly_id": anom_id,
                    "priority": priority,
                    "action_type": "mitigation",
                    "action": mit_action,
                    "justification": (
                        f"Follow-up mitigation for {priority}-severity '{kb['failure_category']}' in {target_svc} "
                        "only after diagnostic confirmation."
                    ),
                    "expected_impact": "Reduce or isolate ongoing fault propagation once preconditions are verified; recovery duration unknown.",
                    "preconditions": preconds,
                    "verification_steps": list(kb.get("verification_steps") or []),
                    "possible_risks": mit_risk["possible_risks"],
                    "requires_human_approval": True,
                    "supporting_log_ids": combined_logs,
                    "supporting_prediction_ids": [pred_id] if pred_id else [],
                    "knowledge_source": f"generic_troubleshooting_playbook ({kb['kb_id']})",
                    "confidence_rationale": "Candidate mitigation requires operator review and pre-check verification.",
                    "limitations": [
                        "Requires human approval prior to execution; automatic remediation is disabled.",
                        "Exact downtime recovery duration cannot be determined from logs alone.",
                    ],
                    "validation_status": "pending",
                }
            )
            rec_idx += 1

    # Prioritize incidents first, then unaddressed elevated predictions
    covered_preds: set[str] = set()
    for inc in incidents[:4]:
        svc = (inc.get("affected_services") or ["unknown"])[0]
        matching_pred = next((p for p in active_preds if p.get("affected_service") == svc), None)
        if matching_pred:
            covered_preds.add(matching_pred["prediction_id"])
        q = f"{inc['title']} {svc} {' '.join(inc.get('affected_components') or [])}"
        _build_actions_for_target(
            target_svc=svc,
            query_text=q,
            priority=inc["severity"],
            inc_id=inc["incident_id"],
            pred_id=matching_pred["prediction_id"] if matching_pred else None,
            anom_id=(inc.get("related_anomaly_ids") or [None])[0],
            log_ids=list(inc.get("evidence_references") or [])[:6],
        )

    for pred in active_preds[:4]:
        if pred["prediction_id"] in covered_preds:
            continue
        prio = "high" if pred["risk_level"] == "high" else "medium"
        _build_actions_for_target(
            target_svc=pred["affected_service"],
            query_text=f"{pred['predicted_issue']} {pred['affected_service']}",
            priority=prio,
            inc_id=None,
            pred_id=pred["prediction_id"],
            anom_id=(pred.get("supporting_anomaly_ids") or [None])[0],
            log_ids=list(pred.get("supporting_log_ids") or [])[:6],
        )

    # Sort cleanly: critical/high before medium/low, and diagnostic before mitigation at equal priority
    prio_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    type_rank = {"diagnostic": 2, "mitigation": 1}
    recommendations.sort(
        key=lambda r: (prio_rank.get(r["priority"], 0), type_rank.get(r["action_type"], 0)),
        reverse=True,
    )
    for idx, rec in enumerate(recommendations, 1):
        rec["recommendation_id"] = f"REC-{idx:03d}"

    # Optional bounded LLM wording refinement (strictly prohibited from adding fake ETAs or bypassing approval)
    llm_calls_inc = 0
    llm_model_used: Optional[str] = None
    total_tok: Optional[int] = None
    use_llm = bool((state.get("config") or {}).get("use_llm_classification", True))
    if use_llm and recommendations:
        try:
            prov = provider or get_llm_provider()
            compact = [
                {
                    "recommendation_id": r["recommendation_id"],
                    "action_type": r["action_type"],
                    "priority": r["priority"],
                    "action": redact_sensitive_line(r["action"], 200),
                    "justification": redact_sensitive_line(r["justification"], 240),
                }
                for r in recommendations[:6]
            ]
            comp = prov.generate_json(
                [
                    {
                        "role": "system",
                        "content": (
                            "You are LogPulse Recommendation Agent. Refine `justification` concisely while keeping all safety qualifiers. "
                            "Do NOT invent company runbooks, exact recovery minutes, cost savings, or infrastructure details. "
                            "Return JSON: {\"recommendations\": [{\"recommendation_id\": \"...\", \"justification\": \"...\"}]}"
                        ),
                    },
                    {"role": "user", "content": json.dumps(compact)},
                ]
            )
            llm_calls_inc = 1
            llm_model_used = f"{comp.provider}/{comp.model}"
            total_tok = comp.total_tokens
            by_rid = {
                str(x.get("recommendation_id")): str(x.get("justification") or "")
                for x in (comp.parsed_json.get("recommendations") or [])
                if isinstance(x, dict)
            }
            for r in recommendations:
                if by_rid.get(r["recommendation_id"]):
                    r["justification"] = by_rid[r["recommendation_id"]][:500]
        except (LLMProviderError, Exception):
            pass

    persist_recommendations(db, analysis_run_id, recommendations)
    rec_json_path = run_dir / "recommendations.json"
    rec_json_path.write_text(json.dumps({"recommendations": recommendations}, indent=2), encoding="utf-8")

    diag_cnt = sum(1 for r in recommendations if r["action_type"] == "diagnostic")
    mit_cnt = sum(1 for r in recommendations if r["action_type"] == "mitigation")
    summary = (
        f"Generated {len(recommendations)} evidence-backed action(s): "
        f"{diag_cnt} non-disruptive diagnostic, {mit_cnt} human-approval mitigation."
    )
    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=summary,
        findings_produced=len(recommendations),
        llm_model=llm_model_used,
        total_tokens=total_tok,
        output_summary={"diagnostic": diag_cnt, "mitigation": mit_cnt},
    )

    return {
        "recommendations": recommendations,
        "recommendation_summary": {"total": len(recommendations), "diagnostic": diag_cnt, "mitigation": mit_cnt},
        "artifact_paths": {"recommendations_json": str(rec_json_path)},
        "completed_tasks": ["recommendation"],
        "llm_call_count": llm_calls_inc,
        "agent_trace": [ev],
    }
