"""Hybrid interpretable candidate generation, weight renormalization, and window deduplication."""
from typing import Any, Dict, List, Optional, Tuple

from app.agents.contracts.schemas import CandidateAnomaly, MetricDeviation

DEFAULT_DETECTOR_WEIGHTS = {
    "statistical_detector": 0.35,
    "isolation_forest": 0.25,
    "event_frequency_spike_detector": 0.20,
    "unseen_event_detector": 0.12,
    "rare_event_detector": 0.12,
    "semantic_novelty_detector": 0.10,
    "trend_detector": 0.15,
    "critical_event_guard": 0.40,
    "sequence_transition_detector": 0.08,
}


def _windows_overlap(a_start: Optional[str], a_end: Optional[str], b_start: Optional[str], b_end: Optional[str]) -> bool:
    if not a_start or not b_start:
        return False
    if a_start == b_start:
        return True
    ae = a_end or a_start
    be = b_end or b_start
    if a_start == ae:
        return b_start <= a_start < be
    if b_start == be:
        return a_start <= b_start < ae
    return a_start < be and b_start < ae


def combine_candidate_anomalies(
    dataset: str,
    run_id: str,
    event_findings: List[Dict[str, Any]],
    metric_findings: List[Dict[str, Any]],
    available_detectors: Optional[List[str]] = None,
) -> List[CandidateAnomaly]:
    """Merge specialist detector outputs into deduplicated, score-normalized anomaly candidates.

    Note: `anomaly_score` reflects combined normalized anomaly intensity (0-100) across available
    detectors; it is NOT a probability of system failure, LLM confidence, or ground-truth severity.
    """
    raw_items: List[Tuple[str, Dict[str, Any]]] = []
    for ef in event_findings:
        raw_items.append(("log_analysis", ef))
    for mf in metric_findings:
        raw_items.append(("metric_intelligence", mf))

    # Group findings for same service + same/overlapping window (or same event_id) to avoid double counting
    groups: List[Dict[str, Any]] = []
    for source_agent, item in raw_items:
        svc = item.get("service") or "(unknown)"
        w_start = item.get("window_start")
        w_end = item.get("window_end")
        eid = item.get("event_id")
        metric = item.get("metric")

        matched_group = None
        for grp in groups:
            if grp["service"] != svc:
                continue
            if eid and grp.get("event_id") == eid:
                matched_group = grp
                break
            if w_start and grp.get("window_start") and _windows_overlap(w_start, w_end, grp["window_start"], grp["window_end"]):
                # Merge same-type / overlapping metric or critical event signals in the same service+window
                if metric == grp.get("primary_metric") or (item.get("detector") == "isolation_forest" and grp.get("has_metric")):
                    matched_group = grp
                    break

        if matched_group is None:
            groups.append(
                {
                    "service": svc,
                    "component": item.get("component") or "(multiple)",
                    "event_id": eid,
                    "primary_metric": metric,
                    "has_metric": source_agent == "metric_intelligence",
                    "window_start": w_start,
                    "window_end": w_end,
                    "items": [(source_agent, item)],
                }
            )
        else:
            matched_group["items"].append((source_agent, item))
            if matched_group["component"] == "(multiple)" and item.get("component"):
                matched_group["component"] = item["component"]
            if source_agent == "metric_intelligence":
                matched_group["has_metric"] = True

    candidates: List[CandidateAnomaly] = []
    for idx, grp in enumerate(groups, 1):
        items = grp["items"]
        detector_scores: Dict[str, float] = {}
        detected_by: List[str] = []
        supporting_ids: List[str] = []
        metrics_list: List[MetricDeviation] = []
        summaries: List[str] = []
        limitations: List[str] = []
        max_sev_rank = 0
        sev_map = {"low": 1, "medium": 2, "high": 3, "critical": 4}
        inv_sev = {1: "low", 2: "medium", 3: "high", 4: "critical"}

        for _, it in items:
            det = it.get("detector") or "unknown"
            if det not in detected_by:
                detected_by.append(det)
            sc = float(it.get("score") or 50.0)
            detector_scores[det] = max(detector_scores.get(det, 0.0), sc)
            for lid in it.get("supporting_log_ids") or []:
                if lid and lid not in supporting_ids:
                    supporting_ids.append(lid)
            if it.get("summary") and it["summary"] not in summaries:
                summaries.append(it["summary"])
            if it.get("insufficient_baseline"):
                msg = "Chronological reference baseline had < 4 windows"
                if msg not in limitations:
                    limitations.append(msg)
            max_sev_rank = max(max_sev_rank, sev_map.get(str(it.get("severity", "medium")), 2))

            if it.get("metric") and it.get("observed") is not None:
                metrics_list.append(
                    MetricDeviation(
                        name=str(it["metric"]),
                        baseline=it.get("baseline"),
                        observed=it.get("observed"),
                        unit=it.get("unit"),
                        observation_count=int(it.get("observation_count") or 0),
                        deviation_percent=it.get("deviation_percent"),
                    )
                )
            elif it.get("feature_deviations"):
                for fd in it["feature_deviations"][:2]:
                    metrics_list.append(
                        MetricDeviation(
                            name=str(fd["feature"]),
                            baseline=fd.get("reference_median"),
                            observed=fd.get("observed"),
                            unit=None,
                            observation_count=int(it.get("observation_count") or 0),
                            deviation_percent=None,
                        )
                    )

        # Renormalize weights strictly across detectors that fired (plus multi-detector agreement boost)
        active_w_sum = sum(DEFAULT_DETECTOR_WEIGHTS.get(d, 0.15) for d in detector_scores)
        if active_w_sum > 0:
            weighted_avg = sum(
                detector_scores[d] * DEFAULT_DETECTOR_WEIGHTS.get(d, 0.15)
                for d in detector_scores
            ) / active_w_sum
        else:
            weighted_avg = 50.0
        # Small bonus for independent corroboration across detectors (capped at 100)
        corroboration_bonus = min(10.0, (len(detector_scores) - 1) * 5.0)
        combined_score = round(min(100.0, weighted_avg + corroboration_bonus), 2)

        first_it = items[0][1]
        if first_it.get("title"):
            title = str(first_it["title"])
        elif first_it.get("event_name"):
            title = str(first_it["event_name"])
        elif first_it.get("detector") == "isolation_forest":
            title = f"Multivariate feature deviation in {grp['service']}"
        else:
            title = f"Anomalous activity in {grp['service']}"

        anom_type = (
            "performance_degradation"
            if any(m.name in ("latency_p95_ms", "operation_duration_p95_ms") for m in metrics_list)
            else "error_spike"
            if any(d in ("statistical_detector", "critical_event_guard") for d in detected_by)
            and any("error" in m.name or "5xx" in m.name or "critical" in m.name for m in metrics_list)
            else first_it.get("category", "event_anomaly")
        )

        candidates.append(
            CandidateAnomaly(
                anomaly_id=f"ANM-{idx:03d}",
                dataset=dataset,
                run_id=run_id,
                title=title,
                anomaly_type=anom_type,
                affected_service=grp["service"],
                affected_component=grp["component"],
                window_start=grp["window_start"],
                window_end=grp["window_end"],
                severity=inv_sev.get(max_sev_rank, "medium"),  # type: ignore[arg-type]
                anomaly_score=combined_score,
                detected_by=detected_by,
                metrics=metrics_list[:5],
                supporting_log_ids=supporting_ids[:10],
                evidence_summary=" ".join(summaries[:2]),
                early_warning_signal=True,
                validation_status="pending",
                limitations=limitations,
                source_agent=items[0][0],
                detector_scores=detector_scores,
            )
        )

    candidates.sort(key=lambda c: -c.anomaly_score)
    # Reassign clean sequential ANM-001..N IDs after ranking
    for i, c in enumerate(candidates, 1):
        c.anomaly_id = f"ANM-{i:03d}"
    return candidates[:30]
