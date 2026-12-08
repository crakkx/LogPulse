"""Event-level anomaly detectors: rare, unseen, frequency spikes, semantic novelty, and intra-service sequences."""
import math
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


def _window_floor(ts_str: str, window_seconds: int = 60) -> Optional[str]:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(ts_str)
        epoch = int(dt.timestamp())
        floored = epoch - (epoch % window_seconds)
        return datetime.fromtimestamp(floored, tz=dt.tzinfo).isoformat()
    except Exception:
        return None


def _window_end(start_iso: str, window_seconds: int = 60) -> str:
    try:
        dt = datetime.fromisoformat(start_iso)
        return datetime.fromtimestamp(dt.timestamp() + window_seconds, tz=dt.tzinfo).isoformat()
    except Exception:
        return start_iso


def detect_rare_events(
    templates: List[Dict[str, Any]],
    classifications: Dict[str, Dict[str, Any]],
    total_records: int,
    max_rare_count: int = 10,
) -> List[Dict[str, Any]]:
    """Detect rare events considering severity/semantic risk so benign routine rare events aren't over-flagged."""
    findings: List[Dict[str, Any]] = []
    if total_records == 0:
        return findings

    freq_cap = max(2, min(max_rare_count, int(total_records * 0.002)))
    for t in templates:
        cnt = int(t.get("count", 0))
        if cnt == 0 or cnt > freq_cap:
            continue
        cls = classifications.get(t["event_id"], {})
        risk = cls.get("semantic_risk", "low")
        levels = t.get("levels") or {}
        has_bad_level = any(k in levels for k in ("ERROR", "CRITICAL", "WARNING"))
        if risk in ("medium", "high", "critical") or has_bad_level or cls.get("is_possible_warning_signal"):
            primary_svc = next(iter((t.get("services") or {"(unknown)": 1}).keys()))
            primary_comp = next(iter((t.get("components") or {"(unknown)": 1}).keys()))
            score = 82.0 if ("CRITICAL" in levels or risk == "critical") else 68.0 if ("ERROR" in levels or risk == "high") else 52.0
            findings.append(
                {
                    "detector": "rare_event_detector",
                    "event_id": t["event_id"],
                    "template_text": t["template_text"],
                    "event_name": cls.get("event_name", "Rare abnormal event"),
                    "category": cls.get("category", "rare_event"),
                    "service": primary_svc,
                    "component": primary_comp,
                    "count": cnt,
                    "baseline_count": t.get("reference_count", 0),
                    "window_start": t.get("first_timestamp"),
                    "window_end": t.get("last_timestamp"),
                    "severity": "critical" if "CRITICAL" in levels else "high" if ("ERROR" in levels or risk == "high") else "medium",
                    "score": score,
                    "supporting_log_ids": t.get("sample_log_ids", [])[:5],
                    "summary": (
                        f"Rare event {t['event_id']} ({cls.get('event_name', 'unusual pattern')}) occurred {cnt} time(s) "
                        f"out of {total_records} records (semantic risk: {risk})."
                    ),
                }
            )
    return sorted(findings, key=lambda x: -x["score"])[:15]


def detect_unseen_events(
    templates: List[Dict[str, Any]],
    classifications: Dict[str, Dict[str, Any]],
    novelty_scores: Dict[str, float],
) -> List[Dict[str, Any]]:
    """Detect templates absent from the chronological reference split with contextual filtering."""
    findings: List[Dict[str, Any]] = []
    for t in templates:
        if not t.get("is_novel"):
            continue
        eid = t["event_id"]
        cls = classifications.get(eid, {})
        risk = cls.get("semantic_risk", "low")
        levels = t.get("levels") or {}
        sem_nov = novelty_scores.get(eid, 0.0)
        is_actionable = (
            risk in ("medium", "high", "critical")
            or any(k in levels for k in ("ERROR", "CRITICAL", "WARNING"))
            or cls.get("is_possible_warning_signal")
            or sem_nov >= 0.45
        )
        if not is_actionable:
            continue
        primary_svc = next(iter((t.get("services") or {"(unknown)": 1}).keys()))
        primary_comp = next(iter((t.get("components") or {"(unknown)": 1}).keys()))
        sev = "critical" if "CRITICAL" in levels else "high" if ("ERROR" in levels or risk == "high") else "medium"
        score = min(95.0, 55.0 + sem_nov * 25.0 + (15.0 if sev in ("high", "critical") else 0.0))
        findings.append(
            {
                "detector": "unseen_event_detector",
                "event_id": eid,
                "template_text": t["template_text"],
                "event_name": cls.get("event_name", "Unseen event template"),
                "category": cls.get("category", "unseen_event"),
                "service": primary_svc,
                "component": primary_comp,
                "count": t.get("eval_count", t.get("count", 0)),
                "baseline_count": 0,
                "semantic_novelty_score": sem_nov,
                "window_start": t.get("first_timestamp"),
                "window_end": t.get("last_timestamp"),
                "severity": sev,
                "score": round(score, 2),
                "supporting_log_ids": t.get("sample_log_ids", [])[:5],
                "summary": (
                    f"Previously unseen template {eid} ({cls.get('event_name', 'novel pattern')}) appeared "
                    f"{t.get('eval_count', t.get('count', 0))} time(s) in evaluation period "
                    f"(semantic novelty={sem_nov:.2f}, risk={risk})."
                ),
            }
        )
    return sorted(findings, key=lambda x: -x["score"])[:15]


def detect_event_frequency_spikes(
    enriched_records: List[Dict[str, Any]],
    classifications: Dict[str, Dict[str, Any]],
    window_seconds: int = 60,
) -> List[Dict[str, Any]]:
    """Detect windowed spikes in event template counts relative to reference windows."""
    ref_counts: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    ref_win_map: Dict[Tuple[str, str, str], int] = Counter()
    eval_win_map: Dict[Tuple[str, str, str], int] = Counter()
    eval_win_logs: Dict[Tuple[str, str, str], List[str]] = defaultdict(list)
    eval_win_comp: Dict[Tuple[str, str, str], Counter] = defaultdict(Counter)

    ref_windows: set[str] = set()
    for r in enriched_records:
        w = _window_floor(r.get("timestamp") or "", window_seconds)
        if not w:
            continue
        svc = r.get("service") or "(unknown)"
        eid = r.get("event_id") or ""
        if r.get("in_reference_split"):
            ref_windows.add(w)
            ref_win_map[(svc, eid, w)] += 1
        else:
            eval_win_map[(svc, eid, w)] += 1
            if len(eval_win_logs[(svc, eid, w)]) < 5:
                eval_win_logs[(svc, eid, w)].append(r["log_id"])
            eval_win_comp[(svc, eid, w)][r.get("component") or "(unknown)"] += 1

    if not ref_windows:
        return []

    # Build per-(service, event_id) reference distribution including zero windows
    all_pairs = {(svc, eid) for svc, eid, _ in ref_win_map} | {(svc, eid) for svc, eid, _ in eval_win_map}
    num_ref = len(ref_windows)
    for svc, eid in all_pairs:
        vals = [ref_win_map.get((svc, eid, w), 0) for w in ref_windows]
        ref_counts[(svc, eid)] = vals

    findings: List[Dict[str, Any]] = []
    for (svc, eid, w), obs_cnt in eval_win_map.items():
        if obs_cnt < 3:
            continue
        cls = classifications.get(eid, {})
        if cls.get("event_type") == "normal" and cls.get("semantic_risk") == "low" and obs_cnt < 10:
            continue
        vals = ref_counts.get((svc, eid), [0] * num_ref)
        mean_ref = sum(vals) / len(vals)
        var_ref = sum((x - mean_ref) ** 2 for x in vals) / max(1, len(vals) - 1)
        std_ref = math.sqrt(var_ref)
        z = (obs_cnt - mean_ref) / max(std_ref, 1.0)
        if z >= 3.0 and obs_cnt >= max(3, mean_ref * 2.0):
            top_comp = eval_win_comp[(svc, eid, w)].most_common(1)[0][0]
            sev = "high" if cls.get("semantic_risk") in ("high", "critical") or z >= 6.0 else "medium"
            score = min(96.0, 55.0 + min(40.0, z * 4.5))
            findings.append(
                {
                    "detector": "event_frequency_spike_detector",
                    "event_id": eid,
                    "event_name": cls.get("event_name", eid),
                    "category": cls.get("category", "event_spike"),
                    "service": svc,
                    "component": top_comp,
                    "window_start": w,
                    "window_end": _window_end(w, window_seconds),
                    "observed": obs_cnt,
                    "baseline": round(mean_ref, 2),
                    "z_score": round(z, 2),
                    "severity": sev,
                    "score": round(score, 2),
                    "supporting_log_ids": eval_win_logs[(svc, eid, w)],
                    "summary": (
                        f"Frequency spike for {eid} ({cls.get('event_name', 'event')}) in {svc}: "
                        f"{obs_cnt} occurrences in {window_seconds}s window vs {mean_ref:.2f} baseline mean (z={z:.2f})."
                    ),
                }
            )
    return sorted(findings, key=lambda x: -x["score"])[:15]


def detect_semantic_novelty(
    templates: List[Dict[str, Any]],
    classifications: Dict[str, Dict[str, Any]],
    novelty_scores: Dict[str, float],
    min_novelty: float = 0.45,
) -> List[Dict[str, Any]]:
    """Flag semantically novel event templates that also carry error/warning context or high risk."""
    findings: List[Dict[str, Any]] = []
    for t in templates:
        eid = t["event_id"]
        nov = novelty_scores.get(eid, 0.0)
        if nov < min_novelty:
            continue
        cls = classifications.get(eid, {})
        levels = t.get("levels") or {}
        if cls.get("semantic_risk") == "low" and not any(k in levels for k in ("ERROR", "CRITICAL", "WARNING")):
            continue
        primary_svc = next(iter((t.get("services") or {"(unknown)": 1}).keys()))
        primary_comp = next(iter((t.get("components") or {"(unknown)": 1}).keys()))
        findings.append(
            {
                "detector": "semantic_novelty_detector",
                "event_id": eid,
                "template_text": t["template_text"],
                "event_name": cls.get("event_name", "Semantically unfamiliar pattern"),
                "category": cls.get("category", "semantic_novelty"),
                "service": primary_svc,
                "component": primary_comp,
                "semantic_novelty_score": nov,
                "count": t.get("count", 0),
                "window_start": t.get("first_timestamp"),
                "window_end": t.get("last_timestamp"),
                "severity": "high" if any(k in levels for k in ("ERROR", "CRITICAL")) else "medium",
                "score": round(min(92.0, 48.0 + nov * 45.0), 2),
                "supporting_log_ids": t.get("sample_log_ids", [])[:5],
                "summary": (
                    f"Semantically unfamiliar event {eid} (cosine novelty={nov:.2f}, risk={cls.get('semantic_risk', 'unknown')}) "
                    f"observed in {primary_svc}."
                ),
            }
        )
    return sorted(findings, key=lambda x: -x["score"])[:10]


def analyze_intra_service_sequences(
    enriched_records: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Lightweight intra-service Markov transition rarity using request_id (strictly no cross-service correlation)."""
    ref_transitions: Counter = Counter()
    ref_totals: Counter = Counter()
    by_service_req: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)

    for r in enriched_records:
        req = r.get("request_id") or ""
        svc = r.get("service") or "(unknown)"
        if req:
            by_service_req[(svc, req)].append(r)

    if len(by_service_req) < 5:
        return []

    for (svc, _), seq in by_service_req.items():
        if len(seq) < 2:
            continue
        in_ref = all(item.get("in_reference_split") for item in seq)
        if in_ref:
            for a, b in zip(seq, seq[1:]):
                pair = (svc, a["event_id"], b["event_id"])
                ref_transitions[pair] += 1
                ref_totals[(svc, a["event_id"])] += 1

    if not ref_transitions:
        return []

    rare_seq_findings: List[Dict[str, Any]] = []
    seen_pairs: set[Tuple[str, str, str]] = set()
    for (svc, _), seq in by_service_req.items():
        if len(seq) < 2 or all(item.get("in_reference_split") for item in seq):
            continue
        for a, b in zip(seq, seq[1:]):
            key = (svc, a["event_id"], b["event_id"])
            if key in seen_pairs:
                continue
            if ref_totals.get((svc, a["event_id"]), 0) >= 5 and ref_transitions.get(key, 0) == 0:
                if b.get("level") in ("ERROR", "CRITICAL", "WARNING") or a.get("level") in ("ERROR", "CRITICAL"):
                    seen_pairs.add(key)
                    rare_seq_findings.append(
                        {
                            "detector": "sequence_transition_detector",
                            "service": svc,
                            "component": b.get("component") or "(unknown)",
                            "from_event_id": a["event_id"],
                            "to_event_id": b["event_id"],
                            "window_start": a.get("timestamp"),
                            "window_end": b.get("timestamp"),
                            "severity": "medium",
                            "score": 54.0,
                            "supporting_log_ids": [a["log_id"], b["log_id"]],
                            "summary": (
                                f"Unusual intra-service sequence transition {a['event_id']} -> {b['event_id']} "
                                f"within {svc} (never observed in {ref_totals[(svc, a['event_id'])]} reference transitions)."
                            ),
                        }
                    )
    return rare_seq_findings[:10]
