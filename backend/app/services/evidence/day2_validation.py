"""Deterministic & Critic Day 2 Verification Engine (Correlations, Predictions, Recommendations)."""
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.agents.contracts.schemas import Day2ValidationVerdict
from app.services.evidence.service import verify_log_ids_in_csv

FORBIDDEN_PROBABILITY_PHRASES = (
    "probability of failure",
    "failure probability",
    "% chance of failure",
    "guaranteed to fail",
)
FORBIDDEN_RECOVERY_ETA_RE = re.compile(
    r"\b(?:recover(?:s|y)?\s+(?:in|within)\s+\d+\s*(?:min|minute|minutes|sec|second|hour|hours)|"
    r"save[sd]?\s+\$\d+|guaranteed\s+(?:recovery|resolution|uptime))\b",
    re.I,
)
DISRUPTIVE_ACTION_RE = re.compile(
    r"\b(?:restart|drain|scale|delete|purge|rollback|failover|reload|reboot|kill)\b", re.I
)


def verify_incident_deterministically(
    incident: Dict[str, Any],
    csv_path: Path,
    verified_anomaly_ids: set[str],
    cutoff_timestamp: Optional[str] = None,
) -> Day2ValidationVerdict:
    verified: List[str] = []
    unsupported: List[str] = []
    errors: List[str] = []
    req_evidence: List[str] = []

    inc_id = str(incident["incident_id"])
    ev_ids = list(incident.get("evidence_references") or [])
    id_chk = verify_log_ids_in_csv(csv_path, ev_ids)

    if not ev_ids or not id_chk["verified_ids"]:
        unsupported.append("Incident lacks verified supporting log_ids in canonical CSV.")
        errors.append("missing_verified_log_ids")
        req_evidence.append("supporting_log_ids")
    elif id_chk["missing_ids"]:
        unsupported.append(f"Non-existent log_id references: {id_chk['missing_ids']}")
        errors.append("hallucinated_log_ids")
        req_evidence.append("valid_log_ids")
    else:
        verified.append(f"Confirmed {len(id_chk['verified_ids'])} incident log reference(s) in canonical CSV.")

    # Cutoff check on evidence rows
    if cutoff_timestamp:
        leaked = [r["log_id"] for r in id_chk["evidence_rows"] if r.get("timestamp") and r["timestamp"] > cutoff_timestamp]
        if leaked:
            errors.append(f"cutoff_leakage_detected: {leaked}")
            unsupported.append("Evidence contains log timestamps after cutoff_timestamp.")

    # Check related anomaly IDs
    missing_anoms = [a for a in (incident.get("related_anomaly_ids") or []) if a not in verified_anomaly_ids]
    if missing_anoms and verified_anomaly_ids:
        errors.append(f"Unknown anomaly references: {missing_anoms}")
        unsupported.append("Incident links non-verified anomaly IDs.")
    elif incident.get("related_anomaly_ids"):
        verified.append(f"Linked anomalies {incident['related_anomaly_ids']} verified.")

    # Check timeline chronology strictly increasing / non-decreasing
    timeline = incident.get("event_timeline") or []
    ts_seq = [e.get("timestamp") for e in timeline if e.get("timestamp")]
    if ts_seq and ts_seq != sorted(ts_seq):
        errors.append("non_chronological_timeline")
        unsupported.append("Incident event timeline is not strictly ordered chronologically.")
        req_evidence.append("sorted_timeline")
    elif timeline:
        verified.append(f"Confirmed chronological ordering across {len(timeline)} timeline event(s).")

    # Check relationship authenticity & proximity overclaiming
    rows_by_id = {r["log_id"]: r for r in id_chk["evidence_rows"]}
    for rel in incident.get("relationships") or []:
        if rel.get("relationship_type") == "temporal_proximity" and rel.get("evidence_status") == "observed":
            errors.append("proximity_marked_observed")
            unsupported.append("Temporal proximity cannot be marked 'observed' proof of dependency/causality.")
            req_evidence.append("qualified_relationship_status")
            break
    else:
        verified.append("All correlation relationships properly distinguish observed vs inferred links.")

    needs_reinvest = bool(errors or unsupported)
    return Day2ValidationVerdict(
        finding_id=inc_id,
        finding_type="correlation",
        status="requires_reinvestigation" if needs_reinvest else "verified",
        verified_claims=verified,
        unsupported_claims=unsupported,
        validation_errors=errors,
        target_agent="correlation" if needs_reinvest else None,
        reinvestigation_task=(
            f"Repair correlation errors for {inc_id}: {', '.join(errors or unsupported)}"
            if needs_reinvest
            else None
        ),
        evidence_required=req_evidence,
    )


def verify_prediction_deterministically(
    prediction: Dict[str, Any],
    csv_path: Path,
    risk_assessments: List[Dict[str, Any]],
    cutoff_timestamp: Optional[str] = None,
) -> Day2ValidationVerdict:
    verified: List[str] = []
    unsupported: List[str] = []
    errors: List[str] = []
    req_evidence: List[str] = []

    pid = str(prediction["prediction_id"])
    pred_type = prediction.get("prediction_type")
    svc = prediction.get("affected_service")

    # 1. Horizon & score type check
    if int(prediction.get("forecast_horizon_minutes") or 0) <= 0:
        errors.append("invalid_forecast_horizon")
        unsupported.append("Forecast horizon must be > 0 minutes.")
    else:
        verified.append(f"Valid horizon ({prediction.get('forecast_horizon_minutes')} min).")

    if prediction.get("score_type") != "heuristic_risk":
        errors.append("invalid_score_type")
        unsupported.append("Prediction risk score must explicitly carry score_type='heuristic_risk'.")

    rationale_low = (prediction.get("confidence_rationale") or "").lower()
    if any(p in rationale_low for p in FORBIDDEN_PROBABILITY_PHRASES):
        errors.append("unsupported_probability_claim")
        unsupported.append("Heuristic risk score cannot be represented as a calibrated failure probability.")

    # 2. Match risk_score against RiskAssessmentRecord
    ra = next((r for r in risk_assessments if r.get("service") == svc), None)
    if ra is not None:
        if abs(float(ra["composite_risk_score"]) - float(prediction["risk_score"])) > 0.5:
            errors.append("risk_score_mismatch")
            unsupported.append(f"Prediction score {prediction['risk_score']} disagrees with computed risk {ra['composite_risk_score']}.")
        else:
            verified.append(f"Risk score {prediction['risk_score']}/100 ({prediction.get('risk_level', 'unknown')}) matches service assessment.")

    # 3. Leakage check & ongoing-failure mislabeling check
    fcs = prediction.get("forecast_metrics") or []
    for fc in fcs:
        hist = fc.get("history_points") or []
        fpts = fc.get("forecast_points") or []
        if cutoff_timestamp and any(str(h.get("timestamp") or "") > cutoff_timestamp for h in hist):
            errors.append("cutoff_leakage_in_history")
            unsupported.append(f"Forecast history for {fc['metric_name']} exceeds cutoff_timestamp {cutoff_timestamp}.")
        if hist and fpts:
            last_hist = str(hist[-1].get("timestamp") or "")
            if any(str(fp.get("timestamp") or "") <= last_hist for fp in fpts):
                errors.append("non_future_forecast_timestamp")
                unsupported.append("Forecast timestamps must be strictly after latest observed window.")
        if pred_type == "forecast_threshold_breach" and fc.get("already_breaching") and not fc.get("predicted_breach_timestamp"):
            # Only invalid if NO metric actually has a future breach while claiming breach
            if not any(other.get("predicted_breach_timestamp") for other in fcs):
                errors.append("ongoing_failure_mislabeled_as_future_prediction")
                unsupported.append("Ongoing threshold breach cannot be presented as a proactive future prediction.")

    if pred_type != "abstained":
        id_chk = verify_log_ids_in_csv(csv_path, list(prediction.get("supporting_log_ids") or []))
        if id_chk["missing_ids"]:
            errors.append("hallucinated_prediction_log_ids")
            unsupported.append(f"Missing log IDs in prediction: {id_chk['missing_ids']}")
        elif id_chk["verified_ids"]:
            verified.append(f"Verified {len(id_chk['verified_ids'])} supporting prediction log record(s).")

    needs_reinvest = bool(errors or unsupported)
    return Day2ValidationVerdict(
        finding_id=pid,
        finding_type="prediction",
        status="requires_reinvestigation" if needs_reinvest else "verified",
        verified_claims=verified,
        unsupported_claims=unsupported,
        validation_errors=errors,
        target_agent="prediction" if needs_reinvest else None,
        reinvestigation_task=(
            f"Correct prediction validation issues on {pid}: {', '.join(errors or unsupported)}"
            if needs_reinvest
            else None
        ),
        evidence_required=req_evidence,
    )


def verify_recommendation_deterministically(
    rec: Dict[str, Any],
    csv_path: Path,
    incident_ids: set[str],
    prediction_ids: set[str],
    anomaly_ids: set[str],
) -> Day2ValidationVerdict:
    verified: List[str] = []
    unsupported: List[str] = []
    errors: List[str] = []
    req_evidence: List[str] = []

    rid = str(rec["recommendation_id"])
    has_target = (
        (rec.get("incident_id") and rec["incident_id"] in incident_ids)
        or (rec.get("prediction_id") and rec["prediction_id"] in prediction_ids)
        or (rec.get("anomaly_id") and rec["anomaly_id"] in anomaly_ids)
    )
    if not has_target:
        errors.append("unlinked_recommendation_target")
        unsupported.append("Recommendation must target a valid incident, prediction, or anomaly in the current run.")
    else:
        verified.append("Linked recommendation target verified in current run.")

    ev_ids = list(rec.get("supporting_log_ids") or [])
    id_chk = verify_log_ids_in_csv(csv_path, ev_ids)
    if id_chk["missing_ids"]:
        errors.append("invalid_evidence_log_ids")
        unsupported.append(f"Invalid supporting_log_ids: {id_chk['missing_ids']}")
    elif not id_chk["verified_ids"]:
        errors.append("missing_evidence_log_ids")
        unsupported.append("Recommendation has zero verified supporting log records.")
    else:
        verified.append(f"Verified {len(id_chk['verified_ids'])} supporting log record(s).")

    if not rec.get("preconditions"):
        errors.append("missing_preconditions")
        unsupported.append("Recommendation lacks explicit operational preconditions.")
        req_evidence.append("preconditions")
    if not rec.get("verification_steps"):
        errors.append("missing_verification_steps")
        unsupported.append("Recommendation lacks post-action verification steps.")
        req_evidence.append("verification_steps")

    action_txt = str(rec.get("action") or "")
    is_disruptive = rec.get("action_type") == "mitigation" or bool(DISRUPTIVE_ACTION_RE.search(action_txt))
    if is_disruptive and not rec.get("requires_human_approval"):
        errors.append("disruptive_action_missing_approval_gate")
        unsupported.append("Disruptive or mitigation action must set requires_human_approval=True.")
        req_evidence.append("requires_human_approval")
    else:
        verified.append("Human approval safety gate verified cleanly.")

    combined_text = f"{rec.get('expected_impact', '')} {rec.get('justification', '')}"
    if FORBIDDEN_RECOVERY_ETA_RE.search(combined_text):
        errors.append("unsupported_recovery_eta_or_savings")
        unsupported.append("Recommendation fabricates exact recovery ETA, cost savings, or guaranteed uptime.")

    needs_reinvest = bool(errors or unsupported)
    return Day2ValidationVerdict(
        finding_id=rid,
        finding_type="recommendation",
        status="requires_reinvestigation" if needs_reinvest else "verified",
        verified_claims=verified,
        unsupported_claims=unsupported,
        validation_errors=errors,
        target_agent="recommendation" if needs_reinvest else None,
        reinvestigation_task=(
            f"Fix recommendation safety/evidence issues on {rid}: {', '.join(errors or unsupported)}"
            if needs_reinvest
            else None
        ),
        evidence_required=req_evidence,
    )
