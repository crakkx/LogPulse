"""Correlation Agent: cross-service event clustering, timeline enrichment, and temporal correlation."""
import json
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.llm.providers.base import BaseLLMProvider
from app.llm.providers.factory import get_llm_provider
from app.models.analysis import CorrelatedEventGroup
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer


def run_correlation_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    analysis_run_id = state["analysis_run_id"]
    verified = list(state.get("verified_anomalies") or [])

    trace = tracer.start_agent_execution(
        agent_name="correlation_agent",
        task_type="correlate_events_cross_service",
        parent_task="supervisor",
        input_summary={"verified_anomalies": len(verified)},
    )
    tracer.update_run_phase("running", "event_correlation", 85.0)

    if not verified:
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary="No verified anomalies to correlate. Skipping correlation.",
        )
        return {
            "correlated_events": [],
            "event_timeline": [],
            "completed_tasks": ["correlation_agent"],
            "agent_trace": [ev],
        }

    # Group anomalies by service
    service_map: Dict[str, List[Dict]] = {}
    for a in verified:
        svc = a.get("affected_service", "unknown")
        service_map.setdefault(svc, []).append(a)

    # Build event timeline sorted by window_start
    timeline = []
    for a in sorted(verified, key=lambda x: x.get("window_start") or ""):
        timeline.append({
            "anomaly_id": a.get("anomaly_id"),
            "service": a.get("affected_service"),
            "component": a.get("affected_component"),
            "severity": a.get("severity"),
            "anomaly_score": a.get("anomaly_score"),
            "window_start": a.get("window_start"),
            "window_end": a.get("window_end"),
            "title": a.get("title"),
            "detected_by": a.get("detected_by", []),
        })

    groups: List[Dict[str, Any]] = []

    if len(service_map) > 1:
        # Cross-service cluster
        services = list({a.get("affected_service") for a in verified})
        anomaly_ids = [a.get("anomaly_id") for a in verified if a.get("anomaly_id")]
        window_starts = [a.get("window_start") for a in verified if a.get("window_start")]
        window_ends = [a.get("window_end") for a in verified if a.get("window_end")]
        groups.append({
            "group_label": f"Cross-service anomaly cluster ({len(services)} services)",
            "affected_services": services,
            "anomaly_ids": anomaly_ids,
            "window_start": min(window_starts) if window_starts else None,
            "window_end": max(window_ends) if window_ends else None,
            "correlation_type": "cross_service_temporal",
            "event_timeline": timeline,
            "context_enrichment": {
                "total_anomalies": len(verified),
                "services_affected": len(services),
                "severity_distribution": _count_severity(verified),
            },
        })
    else:
        # Single-service: cluster high-severity anomalies
        for svc, anomalies in service_map.items():
            high = [a for a in anomalies if a.get("severity") in ("high", "critical")]
            target = high if high else anomalies
            anomaly_ids = [a.get("anomaly_id") for a in target if a.get("anomaly_id")]
            window_starts = [a.get("window_start") for a in target if a.get("window_start")]
            window_ends = [a.get("window_end") for a in target if a.get("window_end")]
            groups.append({
                "group_label": f"Anomaly cluster in {svc}",
                "affected_services": [svc],
                "anomaly_ids": anomaly_ids,
                "window_start": min(window_starts) if window_starts else None,
                "window_end": max(window_ends) if window_ends else None,
                "correlation_type": "single_service_severity_spike",
                "event_timeline": [t for t in timeline if t["service"] == svc],
                "context_enrichment": {
                    "total_anomalies": len(target),
                    "services_affected": 1,
                    "severity_distribution": _count_severity(target),
                },
            })

    # LLM enrichment
    llm_calls = 0
    prov = provider or get_llm_provider()
    if groups:
        try:
            context_str = json.dumps(
                {"groups": [{k: v for k, v in g.items() if k != "event_timeline"} for g in groups]},
                default=str,
            )
            comp = prov.generate_json([
                {
                    "role": "system",
                    "content": (
                        "You are a log intelligence system. For each correlation group, return an enriched "
                        "label and a brief causal hypothesis (1-2 sentences). "
                        "Return JSON: {\"groups\": [{\"group_label\": \"...\", \"causal_hypothesis\": \"...\"}]}"
                    ),
                },
                {"role": "user", "content": context_str[:3000]},
            ])
            llm_calls = 1
            enriched = (comp.parsed_json or {}).get("groups", [])
            for i, eg in enumerate(enriched):
                if i < len(groups):
                    if eg.get("group_label"):
                        groups[i]["group_label"] = eg["group_label"][:256]
                    if eg.get("causal_hypothesis"):
                        groups[i]["context_enrichment"]["causal_hypothesis"] = eg["causal_hypothesis"]
        except Exception:
            pass

    # Persist to DB
    db_groups: List[CorrelatedEventGroup] = []
    for g in groups:
        db_group = CorrelatedEventGroup(
            analysis_run_id=analysis_run_id,
            group_label=g["group_label"],
            affected_services=g["affected_services"],
            anomaly_ids=g["anomaly_ids"],
            window_start=g.get("window_start"),
            window_end=g.get("window_end"),
            correlation_type=g["correlation_type"],
            event_timeline=g["event_timeline"],
            context_enrichment=g["context_enrichment"],
        )
        db.add(db_group)
        db_groups.append(db_group)
    db.commit()
    for dbg in db_groups:
        db.refresh(dbg)
        for g in groups:
            if g["group_label"] == dbg.group_label and "id" not in g:
                g["id"] = dbg.id

    ev = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=(
            f"Correlated {len(verified)} anomalies into {len(groups)} event groups "
            f"across {len(service_map)} services."
        ),
    )
    return {
        "correlated_events": groups,
        "event_timeline": timeline,
        "completed_tasks": ["correlation_agent"],
        "llm_call_count": llm_calls,
        "agent_trace": [ev],
    }


def _count_severity(anomalies: List[Dict]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for a in anomalies:
        s = a.get("severity", "unknown")
        counts[s] = counts.get(s, 0) + 1
    return counts
