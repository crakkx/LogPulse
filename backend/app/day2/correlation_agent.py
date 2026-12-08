"""Correlation Agent — groups Day 1 anomalies into incidents and builds an event timeline.

Link strengths (all format-agnostic, every link records why it was made):
  * strong  — the anomalies' log lines share a request_id / resource id (instance UUID, block id,
              node ...), at any time gap. Very common ids are ignored because they link everything.
  * medium  — onsets within ``gap_seconds`` AND the same Drain3 event type (event_id) or
              semantically similar event templates (cosine similarity of Day 1's embeddings).
  * weak    — onsets within ``cooccurrence_seconds`` only (near-simultaneous). Can be turned off
              with ``link_time_only=False``.
Similar errors far apart in time are NOT merged; they are reported as *recurrence*
("this pattern happened N times before").

Within an incident the earliest anomaly is reported as the *likely* root-cause candidate. Temporal
order is evidence, not proof of causality, and the output says so.
"""
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

from app.day2.artifacts import Day1Run, from_epoch, parse_json_list, to_epoch

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}
_JUNK_IDS = {"null", "none", "nil", "-", "0", "n/a", "na", "unknown", "undefined"}


def _real_id(v: str) -> bool:
    v = (v or "").strip()
    return len(v) >= 3 and v.lower() not in _JUNK_IDS
RANK_SEVERITY = {v: k for k, v in SEVERITY_RANK.items()}


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _base_window_seconds(run: Day1Run) -> int:
    sizes = sorted({int(r.get("window_seconds") or 0) for r in run.window_rows if r.get("window_seconds")})
    return sizes[0] if sizes else 60


def _collect_ids(
    run: Day1Run, anomalies: List[Dict[str, Any]]
) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]], Counter, int]:
    """Per anomaly: request ids and resource ids on its supporting log lines, plus global id frequencies."""
    rows = run.read_enriched(columns=["log_id", "request_id", "resource_ids"])
    freq: Counter = Counter()
    req_by_log: Dict[str, Set[str]] = {}
    res_by_log: Dict[str, Set[str]] = {}
    for r in rows:
        rid = (r.get("request_id") or "").strip()
        reqs = {rid} if _real_id(rid) else set()
        ress = {x for x in parse_json_list(r.get("resource_ids")) if _real_id(x)}
        for i in reqs | ress:
            freq[i] += 1
        lid = str(r.get("log_id"))
        if reqs:
            req_by_log[lid] = reqs
        if ress:
            res_by_log[lid] = ress

    req_per: Dict[str, Set[str]] = {}
    res_per: Dict[str, Set[str]] = {}
    for a in anomalies:
        log_ids = [str(x) for x in (a.get("supporting_log_ids") or [])]
        log_ids += [str(ev.get("log_id")) for ev in (run.evidence.get(a["anomaly_id"], []) or [])]
        req_per[a["anomaly_id"]] = set().union(*[req_by_log.get(l, set()) for l in log_ids]) if log_ids else set()
        res_per[a["anomaly_id"]] = set().union(*[res_by_log.get(l, set()) for l in log_ids]) if log_ids else set()
    return req_per, res_per, freq, len(rows)


def _trace_identifier(run: Day1Run, ident: str, limit: int = 15) -> List[Dict[str, Any]]:
    """All log lines carrying one request/resource id, in time order (bounded): the 'trace_request' tool."""
    out = []
    for r in run.read_enriched(columns=["log_id", "timestamp", "service", "level", "request_id", "resource_ids", "raw_log"]):
        if r.get("request_id") == ident or ident in parse_json_list(r.get("resource_ids")):
            out.append(
                {
                    "log_id": r.get("log_id"),
                    "timestamp": r.get("timestamp"),
                    "service": r.get("service"),
                    "level": r.get("level"),
                    "raw_log": str(r.get("raw_log") or "")[:300],
                }
            )
    out.sort(key=lambda x: str(x["timestamp"] or ""))
    return out[:limit]


def _event_signatures(
    run: Day1Run, anomalies: List[Dict[str, Any]]
) -> Tuple[Dict[str, Set[str]], Dict[str, Optional[np.ndarray]], Dict[str, str], str]:
    """Per anomaly: Drain3 event ids on its log lines, and a mean semantic vector from Day 1 embeddings."""
    rows = run.read_enriched(columns=["log_id", "event_id", "event_template"])
    ev_by_log = {str(r.get("log_id")): str(r.get("event_id")) for r in rows if r.get("event_id")}
    templates = {str(r.get("event_id")): str(r.get("event_template") or "") for r in rows if r.get("event_id")}

    vectors: Dict[str, np.ndarray] = {}
    backend = "none"
    emb_p = run.run_dir / "embeddings.npz"
    if emb_p.exists():
        try:
            z = np.load(emb_p, allow_pickle=True)
            vec = np.asarray(z["vectors"], dtype=float)
            norms = np.linalg.norm(vec, axis=1, keepdims=True)
            vec = vec / np.where(norms > 0, norms, 1.0)
            vectors = {str(e): vec[i] for i, e in enumerate(z["event_ids"])}
            backend = "day1_template_embeddings"
        except Exception:
            vectors = {}

    ev_per: Dict[str, Set[str]] = {}
    sem_per: Dict[str, Optional[np.ndarray]] = {}
    for a in anomalies:
        log_ids = list(a.get("supporting_log_ids") or []) + [
            str(ev.get("log_id")) for ev in (run.evidence.get(a["anomaly_id"], []) or [])
        ]
        evs = {ev_by_log[l] for l in map(str, log_ids) if l in ev_by_log}
        ev_per[a["anomaly_id"]] = evs
        vs = [vectors[e] for e in evs if e in vectors]
        if vs:
            m = np.mean(vs, axis=0)
            n = np.linalg.norm(m)
            sem_per[a["anomaly_id"]] = m / n if n > 0 else None
        else:
            sem_per[a["anomaly_id"]] = None
    return ev_per, sem_per, templates, backend


def _cos(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> Optional[float]:
    if a is None or b is None:
        return None
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def _context_rows(run: Day1Run) -> List[Tuple[str, float, str, str, str]]:
    """Pre-parse (service, epoch, level, category, component) once; reused for every incident."""
    out = []
    for r in run.read_enriched(columns=["service", "component", "level", "timestamp", "event_category"]):
        ep = to_epoch(r.get("timestamp"))
        if ep is None:
            continue
        out.append(
            (
                str(r.get("service") or ""),
                ep,
                str(r.get("level") or "").upper(),
                str(r.get("event_category") or ""),
                str(r.get("component") or ""),
            )
        )
    return out


def _window_context(
    ctx_rows: List[Tuple[str, float, str, str, str]], services: List[str], start: float, end: float
) -> Dict[str, Any]:
    """Count levels/event categories for the incident's services inside its time span (enrichment)."""
    stats: Dict[str, Any] = {"logs_in_span": 0, "error_or_worse": 0, "warnings": 0}
    cats: Counter = Counter()
    comps: Counter = Counter()
    svc = set(services)
    for service, ep, lvl, cat, comp in ctx_rows:
        if service not in svc or ep < start or ep > end:
            continue
        stats["logs_in_span"] += 1
        if lvl in ("ERROR", "CRITICAL", "FATAL"):
            stats["error_or_worse"] += 1
        elif lvl in ("WARNING", "WARN"):
            stats["warnings"] += 1
        if cat:
            cats[cat] += 1
        if comp:
            comps[comp] += 1
    stats["top_event_categories"] = [{"category": c, "count": n} for c, n in cats.most_common(5)]
    stats["top_components"] = [{"component": c, "count": n} for c, n in comps.most_common(5)]
    return stats


def _propagation(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Dict[str, Dict[str, Any]] = {}
    for a in items:
        if a["affected_service"] not in seen:
            seen[a["affected_service"]] = {"service": a["affected_service"], "first_seen": from_epoch(a["_onset"]), "anomaly_id": a["anomaly_id"]}
    return list(seen.values())


def _alternatives(items: List[Dict[str, Any]], links: List[Dict[str, Any]]) -> List[str]:
    types = {r["type"] for l in links for r in l["relationships"]}
    alts = []
    if len(items) == 1:
        alts.append("Isolated anomaly: no other anomaly was linked to it.")
    if types and types <= {"temporal_proximity"}:
        alts.append("Coincidence: the anomalies only overlap in time (e.g. a scheduled job or load burst hitting several components).")
    if "semantic_similarity" in types and not types & {"same_request", "same_resource"}:
        alts.append("Similar but independent failures: matching error text does not mean the same underlying event.")
    if any("volume" in str(a.get("title", "")).lower() or a.get("anomaly_type") == "event_anomaly" for a in items):
        alts.append("Legitimate workload increase could explain volume-based anomalies.")
    if "possible_propagation" in types:
        alts.append("A shared upstream dependency could affect both services without one causing the other.")
    return alts


def _missing_context(links: List[Dict[str, Any]], run: Day1Run) -> List[str]:
    miss = ["Environment, version and service topology are not present in the logs (marked unknown, not inferred)."]
    if not any(l["shared_ids"] for l in links):
        miss.append("No shared request/resource identifier links these anomalies.")
    return miss


def _confidence_rationale(conf: str, links: List[Dict[str, Any]], verified: int, n: int) -> str:
    obs = sum(1 for l in links for r in l["relationships"] if r["status"] == "observed")
    inf = sum(1 for l in links for r in l["relationships"] if r["status"] == "inferred")
    return (
        f"{conf.capitalize()} confidence: {n} anomaly(ies), {verified} verified by Day 1; "
        f"{obs} observed and {inf} inferred relationship(s)."
        + (" Shared identifiers are strong evidence of association, not proof of causality." if conf == "high" else "")
    )


def _incident_graph(items: List[Dict[str, Any]], links: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Lightweight relationship graph (JSON nodes/edges) for one incident."""
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    for a in items:
        nodes[a["anomaly_id"]] = {"id": a["anomaly_id"], "type": "anomaly", "label": str(a.get("title"))[:60], "severity": a.get("severity"), "time": from_epoch(a["_onset"])}
        sid = f"svc:{a['affected_service']}"
        nodes.setdefault(sid, {"id": sid, "type": "service", "label": a["affected_service"]})
        edges.append({"source": a["anomaly_id"], "target": sid, "type": "occurs_in", "status": "observed", "score": 1.0})
        if a.get("affected_component"):
            cid = f"cmp:{a['affected_component']}"
            nodes.setdefault(cid, {"id": cid, "type": "component", "label": a["affected_component"]})
            edges.append({"source": sid, "target": cid, "type": "has_component", "status": "observed", "score": 1.0})
    for l in links:
        for r in l["relationships"]:
            edges.append(
                {
                    "source": l["from"],
                    "target": l["to"],
                    "type": r["type"],
                    "status": r["status"],
                    "score": r["score"],
                    "time_diff_seconds": l["gap_seconds"],
                    "explanation": r["explanation"],
                    "evidence_log_ids": l["evidence_log_ids"],
                }
            )
        for ident in l["shared_ids"][:2]:
            rid = f"id:{ident}"
            nodes.setdefault(rid, {"id": rid, "type": "identifier", "label": ident[:40]})
            for end in (l["from"], l["to"]):
                edges.append({"source": end, "target": rid, "type": "references", "status": "observed", "score": 1.0})
    return {"nodes": list(nodes.values()), "edges": edges}


def run_correlation_agent(run: Day1Run, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    config = dict(config or {})
    base_win = _base_window_seconds(run)
    max_win = max([int(r.get("window_seconds") or 0) for r in run.window_rows] or [base_win])
    gap_seconds = float(config.get("gap_seconds") or max(2 * max_win, 120))
    cooccurrence_seconds = float(config.get("cooccurrence_seconds") or max(2 * base_win, 120))
    semantic_threshold = float(config.get("semantic_threshold") or 0.8)
    link_time_only = bool(config.get("link_time_only", True))
    limitations: List[str] = []

    anomalies = []
    for a in run.all_anomalies:
        onset = to_epoch(a.get("window_start"))
        if onset is None:
            continue
        end = to_epoch(a.get("window_end")) or onset
        anomalies.append({**a, "_onset": onset, "_end": max(end, onset)})
    skipped_no_time = len(run.all_anomalies) - len(anomalies)
    if skipped_no_time:
        limitations.append(f"{skipped_no_time} anomaly(ies) had no timestamp and could not be placed on the timeline.")

    if not anomalies:
        return {
            "agent": "correlation",
            "status": "no_anomalies",
            "config": {"gap_seconds": gap_seconds},
            "incidents": [],
            "timeline": [],
            "dependency_edges": [],
            "limitations": limitations + ["Day 1 produced no timestamped anomalies to correlate."],
        }

    anomalies.sort(key=lambda a: (a["_onset"], -float(a.get("anomaly_score") or 0)))
    req_per, res_per, id_freq, n_logs = _collect_ids(run, anomalies)
    id_cap = max(20, int(0.02 * n_logs))
    usable_req = {aid: {i for i in ids if id_freq.get(i, 0) <= id_cap} for aid, ids in req_per.items()}
    usable_res = {aid: {i for i in ids if id_freq.get(i, 0) <= id_cap} for aid, ids in res_per.items()}
    if not any(usable_req.values()) and not any(usable_res.values()):
        limitations.append(
            "No selective request/resource identifiers on the anomalies' log lines; incidents are linked by time only."
        )

    ev_per, sem_per, templates, sem_backend = _event_signatures(run, anomalies)
    if sem_backend == "none":
        limitations.append("Day 1 template embeddings not found; semantic similarity links were skipped.")

    n = len(anomalies)
    uf = _UnionFind(n)
    links: List[Dict[str, Any]] = []
    for i in range(n):
        for j in range(i + 1, n):
            ai, aj = anomalies[i], anomalies[j]
            a_id, b_id = ai["anomaly_id"], aj["anomaly_id"]
            gap = aj["_onset"] - ai["_onset"]
            shared_req = sorted(usable_req[a_id] & usable_req[b_id])
            shared_res = sorted(usable_res[a_id] & usable_res[b_id])
            same_events = sorted(ev_per[a_id] & ev_per[b_id])
            sim = _cos(sem_per[a_id], sem_per[b_id])
            rels: List[Dict[str, Any]] = []
            if shared_req:
                rels.append({"type": "same_request", "status": "observed", "score": 1.0,
                             "explanation": f"Both anomalies' log lines carry request id {shared_req[0]}."})
            if shared_res:
                rels.append({"type": "same_resource", "status": "observed", "score": 0.9,
                             "explanation": f"Both anomalies' log lines reference resource {shared_res[0]}."})
            within = 0 <= gap <= gap_seconds
            if within and same_events:
                rels.append({"type": "same_event_type", "status": "observed", "score": 0.7,
                             "explanation": f"Same log template {same_events[0]} recurs {round(gap)}s apart."})
            if within and not same_events and sim is not None and sim >= semantic_threshold:
                rels.append({"type": "semantic_similarity", "status": "inferred", "score": round(0.5 + 0.4 * sim, 3),
                             "explanation": f"Event templates are semantically similar (cosine {sim:.2f}), {round(gap)}s apart."})
            if 0 <= gap <= cooccurrence_seconds and (rels or link_time_only):
                rels.append({"type": "temporal_proximity", "status": "inferred", "score": 0.3,
                             "explanation": f"Onsets are {round(gap)}s apart (near-simultaneous); timing alone does not prove a relationship."})
            if not rels:
                continue
            types = {r["type"] for r in rels}
            if types & {"same_request", "same_resource"}:
                strength = "strong"
            elif types & {"same_event_type", "semantic_similarity"}:
                strength = "medium"
            else:
                strength = "weak"
            if ai["affected_service"] != aj["affected_service"] and gap > 0 and strength in ("strong", "medium"):
                rels.append({"type": "possible_propagation", "status": "inferred", "score": 0.4,
                             "explanation": f"{ai['affected_service']} was affected {round(gap)}s before {aj['affected_service']}; propagation is a hypothesis."})
            uf.union(i, j)
            links.append(
                {
                    "from": a_id,
                    "to": b_id,
                    "strength": strength,
                    "reasons": [r["type"] for r in rels],
                    "relationships": rels,
                    "gap_seconds": round(gap, 3),
                    "shared_ids": (shared_req + shared_res)[:5],
                    "shared_event_ids": same_events[:5],
                    "semantic_similarity": round(sim, 3) if sim is not None else None,
                    "evidence_log_ids": (list(ai.get("supporting_log_ids") or [])[:2] + list(aj.get("supporting_log_ids") or [])[:2]),
                }
            )

    ctx_rows = _context_rows(run)
    groups: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        groups[uf.find(i)].append(i)

    incidents: List[Dict[str, Any]] = []
    precedence: Counter = Counter()
    for members in sorted(groups.values(), key=lambda m: anomalies[m[0]]["_onset"]):
        items = [anomalies[i] for i in members]
        ids_in = {a["anomaly_id"] for a in items}
        inc_links = [l for l in links if l["from"] in ids_in and l["to"] in ids_in]
        root = items[0]
        services: List[str] = []
        for a in items:
            if a["affected_service"] not in services:
                services.append(a["affected_service"])
        for x in range(len(services)):
            for y in range(x + 1, len(services)):
                precedence[(services[x], services[y])] += 1

        start = min(a["_onset"] for a in items)
        end = max(a["_end"] for a in items)
        sev_rank = max(SEVERITY_RANK.get(str(a.get("severity")), 2) for a in items)
        max_score = max(float(a.get("anomaly_score") or 0) for a in items)
        score = round(min(100.0, max_score + 5.0 * (len(services) - 1) + 2.0 * (len(items) - 1)), 2)
        has_shared = any(l["strength"] == "strong" for l in inc_links)
        has_medium = any(l["strength"] == "medium" for l in inc_links)
        verified_count = sum(1 for a in items if a.get("validation_status") == "verified")
        if has_shared:
            confidence = "high"
        elif has_medium and verified_count >= 1:
            confidence = "medium"
        else:
            confidence = "low"
        root_events = sorted(ev_per.get(root["anomaly_id"], set()))

        timeline = []
        for a in items:
            ev_rows = run.evidence.get(a["anomaly_id"], []) or []
            first_ev = ev_rows[0] if ev_rows else None
            timeline.append(
                {
                    "time": from_epoch(a["_onset"]),
                    "anomaly_id": a["anomaly_id"],
                    "service": a["affected_service"],
                    "component": a.get("affected_component"),
                    "title": a.get("title"),
                    "anomaly_type": a.get("anomaly_type"),
                    "severity": a.get("severity"),
                    "score": a.get("anomaly_score"),
                    "validation_status": a.get("validation_status"),
                    "evidence_log": (
                        {
                            "log_id": first_ev.get("log_id"),
                            "source_file": first_ev.get("source_file"),
                            "line_number": first_ev.get("line_number"),
                            "raw_log": str(first_ev.get("raw_log") or "")[:400],
                        }
                        if first_ev
                        else None
                    ),
                }
            )

        root_title = str(root.get("title") or "Anomaly")
        title = root_title if root["affected_service"] in root_title else f"{root_title} in {root['affected_service']}"
        if len(services) > 1:
            title += f" → also {', '.join(services[1:4])}"
        incidents.append(
            {
                "incident_id": f"INC-{len(incidents) + 1:03d}",
                "title": title,
                "start": from_epoch(start),
                "end": from_epoch(end),
                "duration_seconds": round(end - start, 3),
                "services": services,
                "components": sorted({str(a.get("affected_component")) for a in items if a.get("affected_component")}),
                "anomaly_ids": [a["anomaly_id"] for a in items],
                "anomaly_types": sorted({str(a.get("anomaly_type")) for a in items}),
                "severity": RANK_SEVERITY[sev_rank],
                "incident_score": score,
                "correlation_confidence": confidence,
                "verified_anomalies": verified_count,
                "root_cause_candidate": {
                    "anomaly_id": root["anomaly_id"],
                    "service": root["affected_service"],
                    "component": root.get("affected_component"),
                    "title": root.get("title"),
                    "anomaly_type": root.get("anomaly_type"),
                    "event_ids": root_events[:5],
                    "event_templates": [templates.get(e, "")[:200] for e in root_events[:3]],
                    "reason": (
                        "Earliest anomaly in the incident"
                        + (" and linked to later anomalies by shared identifiers" if has_shared else "")
                        + ". Temporal order suggests, but does not prove, causality."
                    ),
                },
                "propagation_path": services,
                "propagation_sequence": _propagation(items),
                "link_strengths": dict(Counter(l["strength"] for l in inc_links)),
                "observed_relationships": sorted({r["type"] for l in inc_links for r in l["relationships"] if r["status"] == "observed"}),
                "inferred_relationships": sorted({r["type"] for l in inc_links for r in l["relationships"] if r["status"] == "inferred"}),
                "alternative_explanations": _alternatives(items, inc_links),
                "missing_context": _missing_context(inc_links, run),
                "confidence_rationale": _confidence_rationale(confidence, inc_links, verified_count, len(items)),
                "graph": _incident_graph(items, inc_links),
                "identifier_traces": [
                    {"identifier": ident, "logs": _trace_identifier(run, ident)}
                    for ident in sorted({i for l in inc_links for i in l["shared_ids"]})[:2]
                ],
                "validation_status": "pending",
                "_root_vec": sem_per.get(root["anomaly_id"]),
                "_root_events": set(root_events),
                "links": inc_links,
                "timeline": timeline,
                "context": _window_context(ctx_rows, services, start - gap_seconds / 2, end + gap_seconds / 2),
                "context_not_available": ["environment", "version", "service topology"],
            }
        )

    # Recurrence: an earlier incident whose root cause is the same event type or semantically similar,
    # in the same service. Reported, never merged.
    by_start = sorted(incidents, key=lambda x: x["start"] or "")
    for k, inc in enumerate(by_start):
        prev = []
        root_svc = inc["root_cause_candidate"]["service"]
        for earlier in by_start[:k]:
            if earlier["root_cause_candidate"]["service"] != root_svc:
                continue
            same = bool(inc["_root_events"] & earlier["_root_events"])
            sim = _cos(inc["_root_vec"], earlier["_root_vec"])
            if same or (sim is not None and sim >= semantic_threshold):
                prev.append(earlier["incident_id"])
        inc["recurrence"] = {
            "seen_before": len(prev),
            "previous_incident_ids": prev[-5:],
            "first_seen": next((e["start"] for e in by_start if e["incident_id"] == prev[0]), None) if prev else None,
            "basis": "same root event type or semantically similar root event in the same service",
        }
    for inc in incidents:
        inc.pop("_root_vec", None)
        inc.pop("_root_events", None)

    incidents.sort(key=lambda x: (-SEVERITY_RANK[x["severity"]], -x["incident_score"]))
    for idx, inc in enumerate(incidents, start=1):
        inc["rank"] = idx

    global_timeline = sorted(
        (dict(t, incident_id=inc["incident_id"]) for inc in incidents for t in inc["timeline"]),
        key=lambda t: t["time"] or "",
    )
    dependency_edges = [
        {"from_service": a, "to_service": b, "times_observed_first": c}
        for (a, b), c in precedence.most_common(20)
    ]
    multi = sum(1 for i in incidents if len(i["services"]) > 1)
    return {
        "agent": "correlation",
        "status": "completed",
        "config": {
            "gap_seconds": gap_seconds,
            "cooccurrence_seconds": cooccurrence_seconds,
            "semantic_threshold": semantic_threshold,
            "link_time_only": link_time_only,
            "semantic_backend": sem_backend,
            "base_window_seconds": base_win,
            "identifier_frequency_cap": id_cap,
        },
        "link_strength_totals": dict(Counter(l["strength"] for l in links)),
        "recurring_incidents": sum(1 for i in incidents if i["recurrence"]["seen_before"] > 0),
        "anomalies_considered": len(anomalies),
        "incident_count": len(incidents),
        "multi_service_incidents": multi,
        "incidents": incidents,
        "timeline": global_timeline,
        "dependency_edges": dependency_edges,
        "limitations": limitations
        + ["Root-cause candidates are inferred from temporal order and shared identifiers, not confirmed causality."],
    }
