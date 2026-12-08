"""Unified Day 1 + Day 2 Executive & Operational Final Report Generator (JSON + Markdown)."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider


def generate_unified_final_report(
    analysis_run_id: str,
    dataset: str,
    run_id: str,
    investigation_mode: str,
    cutoff_timestamp: Optional[str],
    day1_summary: Dict[str, Any],
    incidents: List[Dict[str, Any]],
    predictions: List[Dict[str, Any]],
    risk_assessments: List[Dict[str, Any]],
    recommendations: List[Dict[str, Any]],
    day2_validations: List[Dict[str, Any]],
    limitations: List[str],
    skipped_methods: List[Dict[str, str]],
    agent_stats: Dict[str, Any],
    artifact_paths: Dict[str, str],
    final_json_path: Path,
    final_md_path: Path,
    provider: Optional[BaseLLMProvider] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Produce unified Day 1 + Day 2 report while distinguishing observed facts, inferred links, and predictions."""
    verified_anoms = day1_summary.get("top_validated_anomalies") or []
    verified_incs = [i for i in incidents if i.get("validation_status") == "verified"]
    verified_preds = [p for p in predictions if p.get("validation_status") == "verified"]
    verified_recs = [r for r in recommendations if r.get("validation_status") == "verified"]

    high_med_preds = [
        p
        for p in predictions
        if p.get("prediction_type") in ("forecast_threshold_breach", "emerging_risk")
        and p.get("risk_level") in ("high", "medium")
    ]

    fallback_summary = (
        f"LogPulse investigation ({investigation_mode}) for {dataset}/{run_id} verified "
        f"{len(verified_anoms)} anomaly/anomalies, {len(incidents)} correlated incident group(s) "
        f"({len(verified_incs)} verified), {len(high_med_preds)} elevated risk/forecast signal(s), "
        f"and {len(recommendations)} validated troubleshooting recommendation(s)."
    )
    if cutoff_timestamp:
        fallback_summary += f" Replay strictly isolated to logs <= {cutoff_timestamp}."

    exec_summary = fallback_summary
    if use_llm and (verified_anoms or incidents or predictions):
        try:
            prov = provider or get_llm_provider()
            ctx = {
                "dataset": dataset,
                "run_id": run_id,
                "mode": investigation_mode,
                "cutoff": cutoff_timestamp,
                "anomalies": len(verified_anoms),
                "incidents": [
                    {"id": i["incident_id"], "title": i["title"], "services": i["affected_services"], "severity": i["severity"]}
                    for i in incidents[:4]
                ],
                "predictions": [
                    {
                        "id": p["prediction_id"],
                        "service": p["affected_service"],
                        "type": p["prediction_type"],
                        "risk": f"{p['risk_level']} ({p['risk_score']}/100 heuristic)",
                    }
                    for p in predictions[:4]
                ],
                "top_recommendations": [
                    {"id": r["recommendation_id"], "type": r["action_type"], "action": r["action"][:140]}
                    for r in recommendations[:4]
                ],
            }
            comp = prov.generate_json(
                [
                    {
                        "role": "system",
                        "content": (
                            "Write a concise 3-4 sentence executive operational brief over these verified findings. "
                            "Never claim guaranteed root cause, calibrated failure probabilities, or recovery ETAs. "
                            "Return JSON: {\"executive_summary\": \"...\"}"
                        ),
                    },
                    {"role": "user", "content": json.dumps(ctx)},
                ]
            )
            if isinstance(comp.parsed_json.get("executive_summary"), str) and comp.parsed_json["executive_summary"].strip():
                exec_summary = comp.parsed_json["executive_summary"].strip()[:1200]
        except (LLMProviderError, Exception):
            pass

    replay_summary = None
    if cutoff_timestamp:
        replay_outs = [
            {
                "prediction_id": p["prediction_id"],
                "service": p["affected_service"],
                "prediction_type": p["prediction_type"],
                "risk_level": p["risk_level"],
                "outcome": p.get("replay_actual_outcome"),
            }
            for p in predictions
            if p.get("replay_actual_outcome") is not None
        ]
        if replay_outs:
            replay_summary = {
                "cutoff_timestamp": cutoff_timestamp,
                "evaluated_predictions": len(replay_outs),
                "outcomes": replay_outs,
            }

    payload: Dict[str, Any] = {
        "analysis_run_id": analysis_run_id,
        "scope": f"Unified Day 1 + Day 2 Investigation ({investigation_mode})",
        "dataset": dataset,
        "run_id": run_id,
        "investigation_mode": investigation_mode,
        "cutoff_timestamp": cutoff_timestamp,
        "executive_summary": exec_summary,
        "day1_summary": day1_summary,
        "incidents": incidents,
        "predictions": predictions,
        "risk_assessments": risk_assessments,
        "recommendations": recommendations,
        "day2_validations": day2_validations,
        "replay_evaluation": replay_summary,
        "summary_counts": {
            "verified_anomalies": len(verified_anoms),
            "correlated_incidents": len(incidents),
            "verified_incidents": len(verified_incs),
            "predictions_total": len(predictions),
            "verified_predictions": len(verified_preds),
            "elevated_risks": len(high_med_preds),
            "recommendations": len(recommendations),
            "verified_recommendations": len(verified_recs),
        },
        "data_quality_limitations": limitations,
        "skipped_methods": skipped_methods,
        "agent_execution_statistics": agent_stats,
        "artifact_paths": artifact_paths,
    }

    final_json_path.parent.mkdir(parents=True, exist_ok=True)
    final_json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    md_lines = [
        f"# LogPulse Unified Investigation Report — {dataset} / {run_id}",
        f"- **Analysis Run ID:** `{analysis_run_id}`",
        f"- **Mode:** `{investigation_mode}`" + (f" (cutoff: `{cutoff_timestamp}`)" if cutoff_timestamp else ""),
        "",
        "## Executive Summary",
        exec_summary,
        "",
        f"## Summary Counts",
        f"- Verified Anomalies: **{len(verified_anoms)}**",
        f"- Correlated Incidents: **{len(incidents)}** (Verified: {len(verified_incs)})",
        f"- Predictions / Risk Assessments: **{len(predictions)}** (Elevated: {len(high_med_preds)})",
        f"- Actionable Recommendations: **{len(recommendations)}**",
        "",
        "## Correlated Incidents",
    ]
    if not incidents:
        md_lines.append("_No correlated incidents produced._")
    for inc in incidents:
        md_lines.append(
            f"- **{inc['incident_id']} [{inc['severity'].upper()}]** ({', '.join(inc['affected_services'])}) — {inc['title']} "
            f"(confidence={inc['confidence_score']}, validation={inc.get('validation_status')})"
        )

    md_lines.extend(["", "## Predictions & Heuristic Risk Assessments"])
    if not predictions:
        md_lines.append("_No threshold breaches or elevated emerging risks identified._")
    for p in predictions:
        md_lines.append(
            f"- **{p['prediction_id']} [{p['risk_level'].upper()} {p['risk_score']}/100 {p['score_type']}]** "
            f"`{p['affected_service']}` ({p['prediction_type']}, model=`{p['model_used']}`): {p['predicted_issue']}"
        )

    md_lines.extend(["", "## Evidence-Backed Recommendations"])
    if not recommendations:
        md_lines.append("_No recommendations generated._")
    for r in recommendations:
        gate = "Approval Required" if r.get("requires_human_approval") else "Safe Diagnostic"
        md_lines.append(
            f"- **{r['recommendation_id']} [{r['priority'].upper()} · {r['action_type']} · {gate}]** {r['action']}"
        )

    if limitations:
        md_lines.extend(["", "## Limitations & Data Sufficiency"])
        for lim in limitations:
            md_lines.append(f"- {lim}")

    final_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return payload
