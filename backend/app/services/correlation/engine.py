"""Hybrid indexed event correlation, context enrichment, NetworkX event graph, and timeline engine."""
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import duckdb
import networkx as nx
import numpy as np

DEPENDENCY_CUES: List[Tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"\b(keystone|auth_token|identity\s*service|token validation|unauthorized)\b", re.I),
        "identity_service",
        "Authentication / identity dependency reference",
    ),
    (
        re.compile(r"\b(glance|image\s*service|image\s*cache|image_id)\b", re.I),
        "image_service",
        "Image registry / cache dependency reference",
    ),
    (
        re.compile(r"\b(neutron|network|vif|port|subnet|dhcp)\b", re.I),
        "network_service",
        "Networking / Neutron dependency reference",
    ),
    (
        re.compile(r"\b(cinder|volume|block\s*storage|iscsi)\b", re.I),
        "block_storage",
        "Block storage dependency reference",
    ),
    (
        re.compile(r"\b(mysql|postgres|sqlite|database|db_connection|sqlalchemy|pool\s*timeout)\b", re.I),
        "database",
        "Database connectivity reference",
    ),
    (
        re.compile(r"\b(rabbitmq|amqp|oslo\.messaging|kombu|broker|queue)\b", re.I),
        "message_broker",
        "Message queue / RPC broker reference",
    ),
]


def _esc(path: Path) -> str:
    return str(path).replace("'", "''")


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts))
    except Exception:
        return None


def _time_delta_sec(ts_a: Optional[str], ts_b: Optional[str]) -> Optional[float]:
    da = _parse_iso(ts_a)
    db_ = _parse_iso(ts_b)
    if da is None or db_ is None:
        return None
    if (da.tzinfo is None) != (db_.tzinfo is None):
        da = da.replace(tzinfo=None)
        db_ = db_.replace(tzinfo=None)
    return round(abs((db_ - da).total_seconds()), 3)


def _cutoff_clause(cutoff_timestamp: Optional[str], clauses: List[str], params: List[Any]) -> None:
    if cutoff_timestamp:
        clauses.append("(timestamp = '' OR timestamp <= ?)")
        params.append(cutoff_timestamp)


def _fetch_logs_by_ids(
    enriched_parquet_path: Path,
    csv_path: Optional[Path],
    log_ids: List[str],
    cutoff_timestamp: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clean_ids = [str(x).strip() for x in dict.fromkeys(log_ids) if str(x).strip()]
    if not clean_ids:
        return []
    con = duckdb.connect(database=":memory:")
    placeholders = ", ".join(["?"] * len(clean_ids))
    rows_out: List[Dict[str, Any]] = []

    if enriched_parquet_path.exists():
        clauses = [f"log_id IN ({placeholders})"]
        params: List[Any] = [*clean_ids]
        _cutoff_clause(cutoff_timestamp, clauses, params)
        sql = (
            "SELECT log_id, dataset, run_id, source_file, line_number, timestamp, service, component, "
            "level, status_code, request_id, resource_ids, attributes, event_id, event_template, raw_log "
            f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(clauses)}"
        )
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows_out = [dict(zip(cols, r)) for r in cur.fetchall()]
    elif csv_path and csv_path.exists():
        clauses = [f"log_id IN ({placeholders})"]
        params = [*clean_ids]
        _cutoff_clause(cutoff_timestamp, clauses, params)
        sql = (
            "SELECT log_id, dataset, run_id, source_file, line_number, timestamp, service, component, "
            "level, status_code, request_id, resource_ids, attributes, raw_log "
            f"FROM read_csv_auto('{_esc(csv_path)}', all_varchar=true) WHERE {' AND '.join(clauses)}"
        )
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows_out = [dict(zip(cols, r)) for r in cur.fetchall()]

    con.close()
    return _augment_from_csv_provenance(rows_out, csv_path)


def _augment_from_csv_provenance(
    rows: List[Dict[str, Any]],
    csv_path: Optional[Path],
) -> List[Dict[str, Any]]:
    """Attach host & execution_id from canonical CSV when available without loading full dataset."""
    if not rows or not csv_path or not csv_path.exists():
        for r in rows:
            r.setdefault("host", "")
            r.setdefault("execution_id", "")
        return rows
    lids = [str(r["log_id"]) for r in rows if r.get("log_id")]
    if not lids:
        return rows
    con = duckdb.connect(database=":memory:")
    placeholders = ", ".join(["?"] * len(lids))
    extra = con.execute(
        f"SELECT log_id, host, execution_id FROM read_csv_auto('{_esc(csv_path)}', all_varchar=true) "
        f"WHERE log_id IN ({placeholders})",
        lids,
    ).fetchall()
    con.close()
    extra_map = {str(r[0]): (str(r[1] or ""), str(r[2] or "")) for r in extra}
    for r in rows:
        h, ex = extra_map.get(str(r.get("log_id") or ""), ("", ""))
        r.setdefault("host", h)
        r.setdefault("execution_id", ex)
    return rows


def _parse_resource_ids(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if not val:
        return []
    if isinstance(val, str):
        s = val.strip()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except Exception:
                pass
        return [p.strip() for p in s.split(",") if p.strip() and p.strip() != "[]"]
    return []


def trace_request_id(
    enriched_parquet_path: Path,
    request_id: str,
    csv_path: Optional[Path] = None,
    cutoff_timestamp: Optional[str] = None,
    limit: int = 40,
) -> Dict[str, Any]:
    """Indexed DuckDB lookup of events sharing an exact request_id plus fan-out specificity."""
    req = (request_id or "").strip()
    if not req or not enriched_parquet_path.exists():
        return {"request_id": req, "total_count": 0, "is_high_fanout_context": False, "events": []}
    con = duckdb.connect(database=":memory:")
    clauses = ["request_id = ?"]
    params: List[Any] = [req]
    _cutoff_clause(cutoff_timestamp, clauses, params)
    where_sql = " AND ".join(clauses)
    total = int(
        con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {where_sql}",
            params,
        ).fetchone()[0]
    )
    is_high_fanout = total > 150
    order_sql = (
        "ORDER BY CASE WHEN level IN ('CRITICAL', 'ERROR') OR COALESCE(status_code, 0) >= 500 THEN 0 "
        "WHEN level = 'WARNING' THEN 1 ELSE 2 END, timestamp ASC"
    )
    cur = con.execute(
        "SELECT log_id, dataset, run_id, source_file, line_number, timestamp, service, component, "
        "level, status_code, request_id, resource_ids, attributes, event_id, event_template, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {where_sql} {order_sql} LIMIT {int(limit)}",
        params,
    )
    cols = [d[0] for d in cur.description]
    events = [dict(zip(cols, r)) for r in cur.fetchall()]
    con.close()
    events.sort(key=lambda r: (str(r.get("timestamp") or ""), int(r.get("line_number") or 0)))
    events = _augment_from_csv_provenance(events, csv_path)
    return {
        "request_id": req,
        "total_count": total,
        "is_high_fanout_context": is_high_fanout,
        "events": events,
    }


def trace_resource_id(
    enriched_parquet_path: Path,
    resource_id: str,
    csv_path: Optional[Path] = None,
    cutoff_timestamp: Optional[str] = None,
    limit: int = 40,
) -> Dict[str, Any]:
    """Indexed DuckDB lookup of events sharing an exact resource identifier."""
    res_id = (resource_id or "").strip()
    if not res_id or not enriched_parquet_path.exists():
        return {"resource_id": res_id, "total_count": 0, "events": []}
    con = duckdb.connect(database=":memory:")
    clauses = ["resource_ids LIKE ?"]
    params: List[Any] = [f"%{res_id}%"]
    _cutoff_clause(cutoff_timestamp, clauses, params)
    where_sql = " AND ".join(clauses)
    cur = con.execute(
        "SELECT log_id, dataset, run_id, source_file, line_number, timestamp, service, component, "
        "level, status_code, request_id, resource_ids, attributes, event_id, event_template, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {where_sql} ORDER BY timestamp ASC LIMIT 200",
        params,
    )
    cols = [d[0] for d in cur.description]
    raw_rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    con.close()
    exact = [r for r in raw_rows if res_id in _parse_resource_ids(r.get("resource_ids"))]
    exact = _augment_from_csv_provenance(exact[:limit], csv_path)
    return {"resource_id": res_id, "total_count": len(exact), "events": exact}


def get_nearby_log_events(
    enriched_parquet_path: Path,
    anchor_timestamp: str,
    window_seconds: float = 30.0,
    service: Optional[str] = None,
    csv_path: Optional[Path] = None,
    cutoff_timestamp: Optional[str] = None,
    limit: int = 35,
) -> List[Dict[str, Any]]:
    """Retrieve bounded events around an anchor timestamp without cross-run leakage."""
    dt = _parse_iso(anchor_timestamp)
    if dt is None or not enriched_parquet_path.exists():
        return []
    from datetime import timedelta

    start_ts = (dt - timedelta(seconds=window_seconds)).isoformat()
    end_ts = (dt + timedelta(seconds=window_seconds)).isoformat()
    if cutoff_timestamp and end_ts > cutoff_timestamp:
        end_ts = cutoff_timestamp

    con = duckdb.connect(database=":memory:")
    clauses = ["timestamp >= ?", "timestamp <= ?"]
    params: List[Any] = [start_ts, end_ts]
    if service:
        clauses.append("service = ?")
        params.append(service)
    _cutoff_clause(cutoff_timestamp, clauses, params)

    cur = con.execute(
        "SELECT log_id, dataset, run_id, source_file, line_number, timestamp, service, component, "
        "level, status_code, request_id, resource_ids, attributes, event_id, event_template, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(clauses)} "
        "ORDER BY CASE WHEN level IN ('CRITICAL', 'ERROR') OR COALESCE(status_code, 0) >= 500 THEN 0 "
        "WHEN level = 'WARNING' THEN 1 ELSE 2 END, timestamp ASC "
        f"LIMIT {int(limit)}",
        params,
    )
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    con.close()
    rows.sort(key=lambda r: (str(r.get("timestamp") or ""), int(r.get("line_number") or 0)))
    return _augment_from_csv_provenance(rows, csv_path)


def extract_service_context(
    enriched_parquet_path: Path,
    csv_path: Optional[Path],
    service: str,
    cutoff_timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """Gather observed context (components, hosts, versions, environments, dependencies) or return unknown."""
    if not enriched_parquet_path.exists():
        return {"service": service, "environment": "unknown", "version": "unknown", "dependencies": []}
    con = duckdb.connect(database=":memory:")
    clauses = ["service = ?"]
    params: List[Any] = [service]
    _cutoff_clause(cutoff_timestamp, clauses, params)
    cur = con.execute(
        "SELECT component, attributes, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(clauses)} LIMIT 400",
        params,
    )
    rows = cur.fetchall()
    con.close()

    components: Set[str] = set()
    envs: Set[str] = set()
    versions: Set[str] = set()
    hosts: Set[str] = set()
    deps: Dict[str, Dict[str, Any]] = {}

    for comp, attr_s, raw_ln in rows:
        if comp and comp != "(unknown)":
            components.add(str(comp))
        if attr_s:
            try:
                attrs = json.loads(attr_s) if isinstance(attr_s, str) else {}
                if isinstance(attrs, dict):
                    for k in ("env", "environment", "stage"):
                        if attrs.get(k):
                            envs.add(str(attrs[k]))
                    for k in ("version", "release", "app_version", "build"):
                        if attrs.get(k):
                            versions.add(str(attrs[k]))
                    for k in ("host", "node", "instance_host"):
                        if attrs.get(k):
                            hosts.add(str(attrs[k]))
            except Exception:
                pass
        raw_text = str(raw_ln or "")
        for pat, target_dep, desc in DEPENDENCY_CUES:
            if pat.search(raw_text):
                deps[target_dep] = {
                    "target_service": target_dep,
                    "evidence_status": "observed" if target_dep in raw_text.lower() else "inferred",
                    "description": desc,
                }

    # Check canonical CSV hosts if available
    if csv_path and csv_path.exists() and not hosts:
        con = duckdb.connect(database=":memory:")
        h_clauses = ["service = ?", "host != ''"]
        h_params: List[Any] = [service]
        _cutoff_clause(cutoff_timestamp, h_clauses, h_params)
        h_rows = con.execute(
            f"SELECT DISTINCT host FROM read_csv_auto('{_esc(csv_path)}', all_varchar=true) "
            f"WHERE {' AND '.join(h_clauses)} LIMIT 20",
            h_params,
        ).fetchall()
        con.close()
        hosts.update(str(r[0]) for r in h_rows if r[0])

    return {
        "service": service,
        "components": sorted(components),
        "hosts": sorted(hosts),
        "environment": ", ".join(sorted(envs)) if envs else "unknown",
        "version": ", ".join(sorted(versions)) if versions else "unknown",
        "observed_dependencies": list(deps.values()),
    }


def build_candidate_relationships_and_graph(
    dataset: str,
    run_id: str,
    anomalies: List[Dict[str, Any]],
    enriched_parquet_path: Path,
    csv_path: Optional[Path] = None,
    embeddings_npz_path: Optional[Path] = None,
    cutoff_timestamp: Optional[str] = None,
    max_proximity_seconds: float = 60.0,
) -> Dict[str, Any]:
    """Indexed candidate correlation + NetworkX event graph across verified anomalies and fault records."""
    g = nx.MultiDiGraph()

    # 1. Seed log pool strictly from verified anomaly evidence + high-severity/5xx records within cutoff
    seed_ids: List[str] = []
    anom_by_id: Dict[str, Dict[str, Any]] = {}
    for a in anomalies:
        aid = str(a["anomaly_id"])
        anom_by_id[aid] = a
        for lid in a.get("supporting_log_ids") or []:
            seed_ids.append(str(lid))

    seed_rows = _fetch_logs_by_ids(enriched_parquet_path, csv_path, seed_ids, cutoff_timestamp=cutoff_timestamp)
    rows_by_id: Dict[str, Dict[str, Any]] = {r["log_id"]: r for r in seed_rows}

    # Add up to 120 high-severity/5xx logs in the same dataset+run within cutoff so fault chains (e.g. ERROR->CRITICAL->503) appear
    if enriched_parquet_path.exists():
        con = duckdb.connect(database=":memory:")
        clauses = ["(level IN ('CRITICAL', 'ERROR') OR COALESCE(status_code, 0) >= 500)"]
        params: List[Any] = []
        _cutoff_clause(cutoff_timestamp, clauses, params)
        cur = con.execute(
            "SELECT log_id, dataset, run_id, source_file, line_number, timestamp, service, component, "
            "level, status_code, request_id, resource_ids, attributes, event_id, event_template, raw_log "
            f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(clauses)} "
            "ORDER BY timestamp DESC LIMIT 120",
            params,
        )
        cols = [d[0] for d in cur.description]
        high_sev = [dict(zip(cols, r)) for r in cur.fetchall()]
        con.close()
        for r in _augment_from_csv_provenance(high_sev, csv_path):
            rows_by_id.setdefault(r["log_id"], r)

    # 2. Expand focused request_ids and resource_ids via indexed DuckDB queries
    focused_req_ids: Set[str] = set()
    focused_res_ids: Set[str] = set()
    for r in list(rows_by_id.values()):
        req = str(r.get("request_id") or "").strip()
        if req:
            focused_req_ids.add(req)
        for res in _parse_resource_ids(r.get("resource_ids")):
            focused_res_ids.add(res)

    req_fanout: Dict[str, int] = {}
    for req in sorted(focused_req_ids)[:30]:
        tr = trace_request_id(
            enriched_parquet_path, req, csv_path=csv_path, cutoff_timestamp=cutoff_timestamp, limit=25
        )
        req_fanout[req] = tr["total_count"]
        # Only pull related logs for focused requests (not ubiquitous 10k background daemon loops)
        if not tr["is_high_fanout_context"]:
            for ev in tr["events"]:
                rows_by_id.setdefault(ev["log_id"], ev)

    for res in sorted(focused_res_ids)[:30]:
        tr_res = trace_resource_id(
            enriched_parquet_path, res, csv_path=csv_path, cutoff_timestamp=cutoff_timestamp, limit=25
        )
        for ev in tr_res["events"]:
            rows_by_id.setdefault(ev["log_id"], ev)

    # Add anomaly, service, component, request, resource, and log event nodes to NetworkX graph
    for aid, a in anom_by_id.items():
        g.add_node(
            f"anomaly:{aid}",
            node_type="anomaly",
            label=f"{aid}: {a.get('title', '')[:48]}",
            service=a.get("affected_service"),
            severity=a.get("severity"),
            timestamp=a.get("window_start"),
        )
        svc = str(a.get("affected_service") or "unknown")
        g.add_node(f"service:{svc}", node_type="service", label=svc)
        g.add_edge(
            f"anomaly:{aid}",
            f"service:{svc}",
            relationship_type="observed_dependency",
            evidence_status="observed",
            relationship_score=1.0,
            time_delta_seconds=0.0,
            evidence_refs=list(a.get("supporting_log_ids") or [])[:5],
            explanation=f"Anomaly {aid} detected in service {svc}.",
        )
        for lid in a.get("supporting_log_ids") or []:
            if lid in rows_by_id:
                g.add_edge(
                    f"anomaly:{aid}",
                    f"log:{lid}",
                    relationship_type="observed_dependency",
                    evidence_status="observed",
                    relationship_score=1.0,
                    time_delta_seconds=0.0,
                    evidence_refs=[lid],
                    explanation=f"Log {lid} directly supports anomaly {aid}.",
                )

    all_logs = sorted(
        rows_by_id.values(),
        key=lambda r: (str(r.get("timestamp") or ""), int(r.get("line_number") or 0)),
    )[:180]

    for r in all_logs:
        lid = str(r["log_id"])
        svc = str(r.get("service") or "unknown")
        comp = str(r.get("component") or "")
        req = str(r.get("request_id") or "").strip()
        res_list = _parse_resource_ids(r.get("resource_ids"))
        g.add_node(
            f"log:{lid}",
            node_type="log_event",
            label=f"{svc} ({r.get('level') or r.get('status_code') or 'LOG'})",
            timestamp=r.get("timestamp"),
            service=svc,
            component=comp,
            level=r.get("level"),
            status_code=r.get("status_code"),
            raw_excerpt=str(r.get("raw_log") or "")[:180],
        )
        g.add_node(f"service:{svc}", node_type="service", label=svc)
        if comp and comp != "(unknown)":
            g.add_node(f"component:{comp}", node_type="component", label=comp, service=svc)
        if req and req_fanout.get(req, 1) <= 150:
            g.add_node(f"request:{req}", node_type="request", label=req)
            g.add_edge(
                f"log:{lid}",
                f"request:{req}",
                relationship_type="same_request",
                evidence_status="observed",
                relationship_score=0.95,
                time_delta_seconds=0.0,
                evidence_refs=[lid],
                explanation=f"Log {lid} carries request_id={req}.",
            )
        for res_id in res_list:
            g.add_node(f"resource:{res_id}", node_type="resource", label=res_id)
            g.add_edge(
                f"log:{lid}",
                f"resource:{res_id}",
                relationship_type="same_resource",
                evidence_status="observed",
                relationship_score=0.95,
                time_delta_seconds=0.0,
                evidence_refs=[lid],
                explanation=f"Log {lid} references resource {res_id}.",
            )

        # Explicit dependency clues from raw message text
        raw_txt = str(r.get("raw_log") or "")
        for pat, target_dep, desc in DEPENDENCY_CUES:
            if pat.search(raw_txt):
                dep_node = f"service:{target_dep}"
                g.add_node(dep_node, node_type="service", label=target_dep)
                ev_stat = "observed" if target_dep.split("_")[0] in raw_txt.lower() else "inferred"
                g.add_edge(
                    f"service:{svc}",
                    dep_node,
                    relationship_type="observed_dependency" if ev_stat == "observed" else "inferred_dependency",
                    evidence_status=ev_stat,
                    relationship_score=0.85 if ev_stat == "observed" else 0.55,
                    time_delta_seconds=0.0,
                    evidence_refs=[lid],
                    explanation=f"{desc} observed in {svc} log {lid}.",
                )

    # 3. Pairwise relationships over indexed buckets (never O(N^2) over millions)
    by_req: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_res: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_exec: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in all_logs:
        req = str(r.get("request_id") or "").strip()
        if req and req_fanout.get(req, 1) <= 150:
            by_req[req].append(r)
        for res_id in _parse_resource_ids(r.get("resource_ids")):
            by_res[res_id].append(r)
        ex = str(r.get("execution_id") or "").strip()
        if ex and ex != req:
            by_exec[f"{r.get('service')}::{ex}"].append(r)

    relationships: List[Dict[str, Any]] = []

    def _add_rel(
        src: str,
        tgt: str,
        src_type: str,
        tgt_type: str,
        rel_type: str,
        status: str,
        score: float,
        delta: Optional[float],
        refs: List[str],
        explanation: str,
    ) -> None:
        rel = {
            "source_node": src,
            "target_node": tgt,
            "source_type": src_type,
            "target_type": tgt_type,
            "relationship_type": rel_type,
            "evidence_status": status,
            "relationship_score": round(score, 3),
            "time_delta_seconds": delta,
            "evidence_refs": refs,
            "explanation": explanation,
        }
        relationships.append(rel)
        g.add_edge(src, tgt, **rel)

    # Exact request_id correlations
    for req, group in by_req.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda r: (str(r.get("timestamp") or ""), int(r.get("line_number") or 0)))
        for i in range(len(ordered) - 1):
            a_row, b_row = ordered[i], ordered[i + 1]
            dt = _time_delta_sec(a_row.get("timestamp"), b_row.get("timestamp"))
            _add_rel(
                f"log:{a_row['log_id']}",
                f"log:{b_row['log_id']}",
                "log_event",
                "log_event",
                "same_request",
                "observed",
                0.94,
                dt,
                [a_row["log_id"], b_row["log_id"]],
                f"Events share request_id={req} (dt={dt}s); strong association via exact request identifier.",
            )

    # Exact resource_id correlations
    for res_id, group in by_res.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda r: (str(r.get("timestamp") or ""), int(r.get("line_number") or 0)))
        for i in range(len(ordered) - 1):
            a_row, b_row = ordered[i], ordered[i + 1]
            dt = _time_delta_sec(a_row.get("timestamp"), b_row.get("timestamp"))
            _add_rel(
                f"log:{a_row['log_id']}",
                f"log:{b_row['log_id']}",
                "log_event",
                "log_event",
                "same_resource",
                "observed",
                0.90,
                dt,
                [a_row["log_id"], b_row["log_id"]],
                f"Events share resource identifier {res_id} (dt={dt}s).",
            )

    # Optional semantic similarity across templates in embeddings.npz
    tpl_vectors: Dict[str, np.ndarray] = {}
    if embeddings_npz_path and embeddings_npz_path.exists():
        try:
            data = np.load(embeddings_npz_path, allow_pickle=False)
            for eid, vec in zip(data["event_ids"].tolist(), data["vectors"]):
                tpl_vectors[str(eid)] = np.asarray(vec, dtype=np.float32)
        except Exception:
            pass

    # Temporal proximity + semantic similarity strictly kept weak & marked 'inferred'
    # Crucially: DO NOT assert causal propagation between two different services/hosts merely because timestamps are close!
    anom_list = sorted(anomalies, key=lambda a: str(a.get("window_start") or ""))
    for i in range(len(anom_list)):
        for j in range(i + 1, len(anom_list)):
            a1, a2 = anom_list[i], anom_list[j]
            dt = _time_delta_sec(a1.get("window_start"), a2.get("window_start"))
            same_svc = a1.get("affected_service") == a2.get("affected_service")
            lids_1 = set(a1.get("supporting_log_ids") or [])
            lids_2 = set(a2.get("supporting_log_ids") or [])
            reqs_1 = {str(rows_by_id[l].get("request_id") or "") for l in lids_1 if l in rows_by_id} - {""}
            reqs_2 = {str(rows_by_id[l].get("request_id") or "") for l in lids_2 if l in rows_by_id} - {""}
            res_1 = {r for l in lids_1 if l in rows_by_id for r in _parse_resource_ids(rows_by_id[l].get("resource_ids"))}
            res_2 = {r for l in lids_2 if l in rows_by_id for r in _parse_resource_ids(rows_by_id[l].get("resource_ids"))}
            shared_req = sorted(reqs_1 & reqs_2)
            shared_res = sorted(res_1 & res_2)

            if shared_req and any(req_fanout.get(rq, 1) <= 150 for rq in shared_req):
                rq = shared_req[0]
                _add_rel(
                    f"anomaly:{a1['anomaly_id']}",
                    f"anomaly:{a2['anomaly_id']}",
                    "anomaly",
                    "anomaly",
                    "possible_propagation" if (dt is not None and dt <= 10.0) else "same_request",
                    "observed" if dt == 0 or not same_svc else "inferred",
                    0.88,
                    dt,
                    list((lids_1 | lids_2))[:6],
                    f"Anomalies share request_id={rq} within {dt}s; possible propagation within the same request flow.",
                )
            elif shared_res:
                _add_rel(
                    f"anomaly:{a1['anomaly_id']}",
                    f"anomaly:{a2['anomaly_id']}",
                    "anomaly",
                    "anomaly",
                    "same_resource",
                    "observed",
                    0.85,
                    dt,
                    list((lids_1 | lids_2))[:6],
                    f"Anomalies share resource {shared_res[0]} (dt={dt}s).",
                )
            elif dt is not None and dt <= max_proximity_seconds and same_svc:
                _add_rel(
                    f"anomaly:{a1['anomaly_id']}",
                    f"anomaly:{a2['anomaly_id']}",
                    "anomaly",
                    "anomaly",
                    "temporal_proximity",
                    "inferred",
                    round(max(0.35, 0.72 - (dt / max(1.0, max_proximity_seconds)) * 0.3), 3),
                    dt,
                    list((lids_1 | lids_2))[:4],
                    f"Same-service anomalies in {a1['affected_service']} occurred within {dt}s (temporal proximity only; causality unconfirmed).",
                )

    return {
        "dataset": dataset,
        "run_id": run_id,
        "graph": g,
        "rows_by_id": rows_by_id,
        "req_fanout": req_fanout,
        "relationships": relationships,
        "anomalies_by_id": anom_by_id,
    }


def group_incidents_from_graph(
    graph_bundle: Dict[str, Any],
    enriched_parquet_path: Path,
    csv_path: Optional[Path] = None,
    cutoff_timestamp: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Cluster verified anomalies & strong request/resource chains into distinct CorrelatedIncident records."""
    g: nx.MultiDiGraph = graph_bundle["graph"]
    rows_by_id: Dict[str, Dict[str, Any]] = graph_bundle["rows_by_id"]
    anom_by_id: Dict[str, Dict[str, Any]] = graph_bundle["anomalies_by_id"]
    dataset = graph_bundle["dataset"]
    run_id = graph_bundle["run_id"]

    # Build an undirected clustering projection ONLY over strong observed/same-service links
    # Weak inferred cross-service temporal links intentionally stay excluded from merging unrelated faults!
    cluster_g = nx.Graph()
    for aid in anom_by_id:
        cluster_g.add_node(f"anomaly:{aid}")
    for u, v, data in g.edges(data=True):
        rtype = data.get("relationship_type")
        if rtype in ("same_request", "same_resource", "possible_propagation"):
            cluster_g.add_edge(u, v)
        elif rtype == "observed_dependency" and (
            u.startswith("anomaly:") and v.startswith("log:")
        ) or (v.startswith("anomaly:") and u.startswith("log:")):
            cluster_g.add_edge(u, v)
        elif rtype == "temporal_proximity" and data.get("relationship_score", 0.0) >= 0.55:
            # Check same service strictly before clustering
            ua, va = anom_by_id.get(u.replace("anomaly:", "")), anom_by_id.get(v.replace("anomaly:", ""))
            if ua and va and ua.get("affected_service") == va.get("affected_service"):
                cluster_g.add_edge(u, v)

    components = list(nx.connected_components(cluster_g))
    incident_clusters: List[Dict[str, Any]] = []
    seen_anoms: Set[str] = set()

    for comp in components:
        comp_anoms = sorted(n.replace("anomaly:", "") for n in comp if n.startswith("anomaly:"))
        if not comp_anoms:
            continue
        seen_anoms.update(comp_anoms)
        comp_logs = [n.replace("log:", "") for n in comp if n.startswith("log:") and n.replace("log:", "") in rows_by_id]
        incident_clusters.append({"anomaly_ids": comp_anoms, "log_ids": comp_logs})

    # Also ensure every anomaly appears at least once if isolated
    for aid in sorted(anom_by_id):
        if aid not in seen_anoms:
            incident_clusters.append(
                {
                    "anomaly_ids": [aid],
                    "log_ids": [l for l in (anom_by_id[aid].get("supporting_log_ids") or []) if l in rows_by_id],
                }
            )

    sev_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    inv_sev = {4: "critical", 3: "high", 2: "medium", 1: "low"}

    # Prioritize multi-anomaly / high-severity clusters first so INC-001 highlights most impactful correlated incident
    incident_clusters.sort(
        key=lambda c: (
            len(c["anomaly_ids"]) > 1,
            max((sev_rank.get(anom_by_id[a]["severity"], 1) for a in c["anomaly_ids"]), default=1),
            len(c["log_ids"]),
        ),
        reverse=True,
    )

    service_ctx_cache: Dict[str, Dict[str, Any]] = {}
    incidents_out: List[Dict[str, Any]] = []

    for idx, cl in enumerate(incident_clusters[:15], 1):
        inc_id = f"INC-{idx:03d}"
        a_objs = [anom_by_id[aid] for aid in cl["anomaly_ids"]]
        svcs = sorted({str(a["affected_service"]) for a in a_objs})
        comps = sorted(
            {
                str(a["affected_component"])
                for a in a_objs
                if a.get("affected_component") and a["affected_component"] != "(multiple)"
            }
        )

        # Gather all supporting logs plus same_request/same_resource neighbor logs in graph
        inc_log_ids: Set[str] = set(cl["log_ids"])
        for a in a_objs:
            inc_log_ids.update(str(lid) for lid in (a.get("supporting_log_ids") or []) if lid in rows_by_id)
        for lid in list(inc_log_ids):
            ln = f"log:{lid}"
            if ln in g:
                for _, nbr, edata in g.edges(ln, data=True):
                    if nbr.startswith("log:") and edata.get("relationship_type") in ("same_request", "same_resource"):
                        inc_log_ids.add(nbr.replace("log:", ""))
                for pred, _, edata in g.in_edges(ln, data=True):
                    if pred.startswith("log:") and edata.get("relationship_type") in ("same_request", "same_resource"):
                        inc_log_ids.add(pred.replace("log:", ""))

        log_rows = [rows_by_id[lid] for lid in inc_log_ids if lid in rows_by_id]
        log_rows.sort(key=lambda r: (str(r.get("timestamp") or ""), int(r.get("line_number") or 0)))

        # Build chronological timeline
        timeline: List[Dict[str, Any]] = []
        anom_for_log: Dict[str, str] = {}
        for a in a_objs:
            for lid in a.get("supporting_log_ids") or []:
                anom_for_log.setdefault(str(lid), a["anomaly_id"])

        for seq_i, r in enumerate(log_rows[:40], 1):
            svc = str(r.get("service") or "unknown")
            if svc not in svcs and svc != "unknown":
                svcs.append(svc)
            comp_name = str(r.get("component") or "")
            if comp_name and comp_name != "(unknown)" and comp_name not in comps:
                comps.append(comp_name)
            res_ids = _parse_resource_ids(r.get("resource_ids"))
            status_suffix = f" HTTP {r['status_code']}" if r.get("status_code") else ""
            tpl_summary = str(r.get("event_template") or r.get("raw_log") or "")[:180]
            timeline.append(
                {
                    "sequence_index": seq_i,
                    "timestamp": str(r.get("timestamp") or "") or None,
                    "log_id": r["log_id"],
                    "anomaly_id": anom_for_log.get(r["log_id"]),
                    "service": svc,
                    "component": comp_name or None,
                    "level": r.get("level"),
                    "event_id": r.get("event_id"),
                    "request_id": r.get("request_id") or None,
                    "resource_ids": res_ids,
                    "evidence_status": "observed",
                    "summary": f"[{svc}] {r.get('level') or 'INFO'}{status_suffix}: {tpl_summary}",
                    "raw_log_excerpt": str(r.get("raw_log") or "")[:240],
                }
            )

        # Subgraph nodes & edges belonging to this incident
        inc_node_ids: Set[str] = {f"anomaly:{aid}" for aid in cl["anomaly_ids"]} | {f"log:{r['log_id']}" for r in log_rows}
        extra_nodes: Set[str] = set()
        inc_edges: List[Dict[str, Any]] = []
        for u, v, data in g.edges(data=True):
            if u in inc_node_ids or v in inc_node_ids:
                if v.startswith(("service:", "request:", "resource:")):
                    extra_nodes.add(v)
                if u.startswith(("service:", "request:", "resource:")):
                    extra_nodes.add(u)
                if u in inc_node_ids and (v in inc_node_ids or v in extra_nodes):
                    inc_edges.append(
                        {
                            "source_node": u,
                            "target_node": v,
                            "source_type": g.nodes[u].get("node_type", "log_event"),
                            "target_type": g.nodes[v].get("node_type", "service"),
                            "relationship_type": data.get("relationship_type", "observed_dependency"),
                            "evidence_status": data.get("evidence_status", "observed"),
                            "relationship_score": float(data.get("relationship_score", 0.5)),
                            "time_delta_seconds": data.get("time_delta_seconds"),
                            "evidence_refs": list(data.get("evidence_refs") or []),
                            "explanation": str(data.get("explanation") or ""),
                        }
                    )

        graph_nodes = [
            {
                "id": nid,
                "node_type": g.nodes[nid].get("node_type", "unknown"),
                "label": g.nodes[nid].get("label", nid),
                "service": g.nodes[nid].get("service"),
                "severity": g.nodes[nid].get("severity"),
                "timestamp": g.nodes[nid].get("timestamp"),
            }
            for nid in sorted(inc_node_ids | extra_nodes)
            if nid in g.nodes
        ]

        # Enrich context per service
        ctx_by_svc: Dict[str, Any] = {}
        missing_ctx: List[str] = []
        for svc in sorted(set(svcs)):
            if svc not in service_ctx_cache:
                service_ctx_cache[svc] = extract_service_context(
                    enriched_parquet_path, csv_path, svc, cutoff_timestamp=cutoff_timestamp
                )
            ctx_by_svc[svc] = service_ctx_cache[svc]
            if service_ctx_cache[svc]["environment"] == "unknown":
                if "Deployment environment metadata unavailable in logs" not in missing_ctx:
                    missing_ctx.append("Deployment environment metadata unavailable in logs")
            if service_ctx_cache[svc]["version"] == "unknown":
                if "Service software version metadata unavailable in logs" not in missing_ctx:
                    missing_ctx.append("Service software version metadata unavailable in logs")
        missing_ctx.append("Complete upstream/downstream infrastructure topology unavailable")

        # Determine start/end timestamps cleanly
        all_ts = [t["timestamp"] for t in timeline if t.get("timestamp")] + [
            str(a.get("window_start")) for a in a_objs if a.get("window_start")
        ]
        all_end_ts = [t["timestamp"] for t in timeline if t.get("timestamp")] + [
            str(a.get("window_end")) for a in a_objs if a.get("window_end")
        ]
        start_ts = min(all_ts) if all_ts else None
        end_ts = max(all_end_ts) if all_end_ts else start_ts

        # Identify possible initiating event & propagation sequence strictly with observed/inferred qualifiers
        init_ev = {}
        prop_seq: List[Dict[str, Any]] = []
        if timeline:
            first_err = next(
                (t for t in timeline if t.get("level") in ("CRITICAL", "ERROR")),
                timeline[0],
            )
            init_ev = {
                "log_id": first_err.get("log_id"),
                "timestamp": first_err.get("timestamp"),
                "service": first_err.get("service"),
                "component": first_err.get("component"),
                "request_id": first_err.get("request_id"),
                "evidence_status": "observed_earliest_signal",
                "summary": first_err.get("summary"),
                "note": "Earliest correlated signal in this incident group; true upstream root cause requires downstream/upstream service telemetry.",
            }
            for step in timeline[:8]:
                prop_seq.append(
                    {
                        "sequence_index": step["sequence_index"],
                        "timestamp": step["timestamp"],
                        "service": step["service"],
                        "component": step["component"],
                        "log_id": step["log_id"],
                        "evidence_status": step["evidence_status"],
                        "summary": step["summary"],
                    }
                )

        has_shared_req = any(e["relationship_type"] == "same_request" for e in inc_edges)
        has_shared_res = any(e["relationship_type"] == "same_resource" for e in inc_edges)
        conf_score = 0.86 if has_shared_req or has_shared_res else (0.68 if len(a_objs) > 1 else 0.62)
        rationale_parts = []
        if has_shared_req:
            rationale_parts.append("exact shared request_id links across correlated records")
        if has_shared_res:
            rationale_parts.append("exact shared resource identifier links")
        if not rationale_parts:
            rationale_parts.append("intra-service anomaly evidence without external topology verification")

        max_sev = inv_sev[max((sev_rank.get(a["severity"], 2) for a in a_objs), default=2)]
        title = (
            a_objs[0]["title"]
            if len(a_objs) == 1 and not has_shared_req
            else f"{', '.join(sorted(set(svcs)))}: Correlated {a_objs[0]['title']}"
        )

        alt_exps = [
            "Independent transient fault coincidence cannot be completely excluded without distributed tracing spans.",
            "External upstream dependency outage is possible where downstream services only log middleware errors.",
        ]

        ev_refs = list(dict.fromkeys([r["log_id"] for r in log_rows] + [lid for a in a_objs for lid in (a.get("supporting_log_ids") or [])]))[:30]

        incidents_out.append(
            {
                "incident_id": inc_id,
                "dataset": dataset,
                "run_id": run_id,
                "title": title[:500],
                "incident_type": "request_chain_incident" if has_shared_req else ("resource_correlated_incident" if has_shared_res else "single_service_incident_group"),
                "severity": max_sev,
                "confidence_score": round(conf_score, 3),
                "confidence_rationale": f"Confidence grounded in {', '.join(rationale_parts)}.",
                "related_anomaly_ids": cl["anomaly_ids"],
                "affected_services": sorted(set(svcs)),
                "affected_components": sorted(set(comps)),
                "start_timestamp": start_ts,
                "end_timestamp": end_ts,
                "context_enrichment": ctx_by_svc,
                "event_timeline": timeline,
                "relationship_graph": {"nodes": graph_nodes, "edges": inc_edges[:120]},
                "relationships": inc_edges[:60],
                "evidence_references": ev_refs,
                "possible_initiating_event": init_ev,
                "possible_propagation_sequence": prop_seq,
                "alternative_explanations": alt_exps,
                "missing_context": missing_ctx,
                "validation_status": "pending",
                "limitations": [],
            }
        )

    return incidents_out
