"""Day 1 final report & Day 2 handoff generator (JSON and Markdown)."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider


def generate_day1_reports(
    analysis_run_id: str,
    dataset: str,
    run_id: str,
    schema_profile: Dict[str, Any],
    event_summary: Dict[str, Any],
    metric_summary: Dict[str, Any],
    baselines_payload: Dict[str, Any],
    verified_anomalies: List[Dict[str, Any]],
    unresolved_findings: List[Dict[str, Any]],
    evidence_by_anomaly: Dict[str, List[Dict[str, Any]]],
    limitations: List[str],
    skipped_methods: List[Dict[str, str]],
    agent_stats: Dict[str, Any],
    artifact_paths: Dict[str, str],
    summary_json_path: Path,
    summary_md_path: Path,
    provider: Optional[BaseLLMProvider] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Generate structured Day 1 JSON + Markdown summaries with strict Day 1 scope guardrails."""
    affected_services = sorted({a["affected_service"] for a in verified_anomalies})
    affected_components = sorted(
        {a["affected_component"] for a in verified_anomalies if a.get("affected_component")}
    )

    # Extract baseline and evaluation time bounds from baselines payload
    b_entries = list((baselines_payload.get("baselines") or {}).values())
    b_starts = [b["reference_period_start"] for b in b_entries if b.get("reference_period_start")]
    b_ends = [b["reference_period_end"] for b in b_entries if b.get("reference_period_end")]
    baseline_period = {
        "reference_type": baselines_payload.get("reference_type", "chronological_split"),
        "start": min(b_starts) if b_starts else None,
        "end": max(b_ends) if b_ends else None,
    }
    evaluation_period = {
        "start": schema_profile.get("first_timestamp"),
        "end": schema_profile.get("last_timestamp"),
        "duration_seconds": schema_profile.get("duration_seconds"),
    }

    methods_used = sorted(
        {
            "Drain3 template mining",
            "Chronological baseline isolation",
            *(metric_summary.get("detectors_executed") or []),
            *(event_summary.get("detectors_executed") or []),
        }
    )

    # Concise executive summary (LLM-polished over verified anomalies only, or deterministic)
    if verified_anomalies:
        fallback_exec = (
            f"Day 1 multi-agent analysis of {dataset}/{run_id} ({schema_profile.get('total_records', 0)} records) "
            f"verified {len(verified_anomalies)} anomalous observation(s) across services {', '.join(affected_services)}. "
            f"Top finding: {verified_anomalies[0]['title']} (score {verified_anomalies[0]['anomaly_score']}, "
            f"severity {verified_anomalies[0]['severity']})."
        )
    else:
        fallback_exec = (
            f"Day 1 multi-agent analysis of {dataset}/{run_id} ({schema_profile.get('total_records', 0)} records) "
            "completed with no verified anomalies exceeding statistical, ML, or semantic thresholds."
        )

    executive_summary = fallback_exec
    if use_llm and verified_anomalies:
        try:
            prov = provider or get_llm_provider()
            compact_findings = [
                {
                    "anomaly_id": a["anomaly_id"],
                    "title": a["title"],
                    "service": a["affected_service"],
                    "severity": a["severity"],
                    "score": a["anomaly_score"],
                    "window_start": a.get("window_start"),
                    "evidence_summary": a.get("evidence_summary", "")[:240],
                }
                for a in verified_anomalies[:8]
            ]
            comp = prov.generate_json(
                [
                    {
                        "role": "system",
                        "content": (
                            "Summarize verified Day 1 anomalies concisely in 2-3 factual sentences. "
                            "Do NOT claim root cause analysis, cross-service causality, future failure prediction, or remediation. "
                            "Return JSON: {\"executive_summary\": \"...\"}"
                        ),
                    },
                    {"role": "user", "content": json.dumps(compact_findings)},
                ]
            )
            if isinstance(comp.parsed_json.get("executive_summary"), str):
                executive_summary = comp.parsed_json["executive_summary"][:1000]
        except (LLMProviderError, Exception):
            pass

    early_warnings = [
        {
            "anomaly_id": a["anomaly_id"],
            "title": a["title"],
            "service": a["affected_service"],
            "component": a["affected_component"],
            "severity": a["severity"],
            "window_start": a.get("window_start"),
            "window_end": a.get("window_end"),
            "supporting_log_ids": a.get("supporting_log_ids", [])[:5],
        }
        for a in verified_anomalies
        if a.get("early_warning_signal", True)
    ]

    summary_payload: Dict[str, Any] = {
        "analysis_run_id": analysis_run_id,
        "scope": "Day 1 — Anomaly & Early Warning Detection (No future prediction or cross-service RCA)",
        "executive_summary": executive_summary,
        "dataset_overview": {
            "dataset": dataset,
            "run_id": run_id,
            "total_records": schema_profile.get("total_records", 0),
            "services": schema_profile.get("services", []),
            "canonical_metrics": list((schema_profile.get("canonical_metrics") or {}).keys()),
            "dynamic_metrics": list((schema_profile.get("dynamic_metrics") or {}).keys()),
        },
        "analysis_methods_used": methods_used,
        "analysis_methods_skipped": skipped_methods,
        "baseline_period": baseline_period,
        "evaluation_period": evaluation_period,
        "top_validated_anomalies": verified_anomalies,
        "affected_services": affected_services,
        "affected_components": affected_components,
        "observed_early_warning_signals": early_warnings,
        "unresolved_findings": unresolved_findings,
        "data_quality_limitations": limitations,
        "agent_execution_statistics": agent_stats,
        "day2_handoff": {
            "ready_for_day2": True,
            "artifact_paths": artifact_paths,
            "verified_anomaly_ids": [a["anomaly_id"] for a in verified_anomalies],
            "affected_services": affected_services,
            "time_windows_with_signals": [
                {
                    "anomaly_id": a["anomaly_id"],
                    "service": a["affected_service"],
                    "window_start": a.get("window_start"),
                    "window_end": a.get("window_end"),
                }
                for a in verified_anomalies
                if a.get("window_start")
            ],
            "novel_event_ids": event_summary.get("novel_event_ids", []),
            "limitations_to_respect": limitations,
        },
    }

    summary_json_path.parent.mkdir(parents=True, exist_ok=True)
    summary_json_path.write_text(
        json.dumps(summary_payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    md_lines: List[str] = [
        f"# LogPulse — Day 1 Multi-Agent Intelligence Report ({dataset} / {run_id})",
        "",
        "> **Scope:** Day 1 Early Anomaly Detection & Evidence Verification. Does not assert future incident prediction, cross-service root cause analysis, or automated remediation.",
        "",
        "## Executive Summary",
        "",
        executive_summary,
        "",
        "## Dataset & Time Windows",
        "",
        f"- **Dataset / Run:** `{dataset}` / `{run_id}`",
        f"- **Total Records:** {schema_profile.get('total_records', 0)}",
        f"- **Baseline Period:** {baseline_period['start'] or 'N/A'} to {baseline_period['end'] or 'N/A'} (`{baseline_period['reference_type']}`)",
        f"- **Evaluation Period:** {evaluation_period['start'] or 'N/A'} to {evaluation_period['end'] or 'N/A'}",
        f"- **Verified Anomalies:** {len(verified_anomalies)} | **Unresolved Findings:** {len(unresolved_findings)}",
        "",
        "## Ranked Validated Anomalies",
        "",
    ]

    if not verified_anomalies:
        md_lines.append("No anomalies passed verification thresholds in this run.")
    else:
        for a in verified_anomalies:
            md_lines.extend(
                [
                    f"### {a['anomaly_id']} — {a['title']} (`{a['severity']}`, score: {a['anomaly_score']})",
                    f"- **Service / Component:** `{a['affected_service']}` / `{a['affected_component']}`",
                    f"- **Time Window:** `{a.get('window_start') or 'N/A'}` → `{a.get('window_end') or 'N/A'}`",
                    f"- **Detectors:** {', '.join(a.get('detected_by', []))}",
                    f"- **Summary:** {a.get('evidence_summary', '')}",
                ]
            )
            if a.get("metrics"):
                for m in a["metrics"]:
                    md_lines.append(
                        f"  - Metric `{m['name']}`: observed={m.get('observed')} vs baseline={m.get('baseline')} (n={m.get('observation_count', 0)})"
                    )
            ev_rows = evidence_by_anomaly.get(a["anomaly_id"], [])
            if ev_rows:
                md_lines.append("- **Supporting Evidence Snippet:**")
                md_lines.append("```text")
                md_lines.append(f"[{ev_rows[0]['source_file']}:{ev_rows[0]['line_number']}] {ev_rows[0]['raw_log']}")
                md_lines.append("```")
            md_lines.append("")

    if unresolved_findings:
        md_lines.extend(["## Unresolved Findings (Insufficient Evidence)", ""])
        for u in unresolved_findings:
            md_lines.append(
                f"- `{u['anomaly_id']}` ({u['affected_service']}): {u['title']} — status: `{u['validation_status']}`"
            )
        md_lines.append("")

    md_lines.extend(["## Limitations & Skipped Methods", ""])
    for lim in limitations or ["None flagged."]:
        md_lines.append(f"- {lim}")
    for sk in skipped_methods:
        md_lines.append(f"- Skipped `{sk.get('method', 'unknown')}`: {sk.get('reason', '')}")

    summary_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return summary_payload
