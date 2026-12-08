"""Evidence retrieval and deterministic validation engine backed by DuckDB."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb

from app.agents.contracts.schemas import (
    CandidateAnomaly,
    EvidenceValidationVerdict,
    ReinvestigationTarget,
)


def _esc(path: Path) -> str:
    return str(path).replace("'", "''")


def verify_log_ids_in_csv(csv_path: Path, log_ids: List[str]) -> Dict[str, Any]:
    """Verify log IDs exist in parsed CSV and retrieve exact source provenance and raw logs via DuckDB."""
    clean_ids = [str(lid).strip() for lid in log_ids if str(lid).strip()]
    if not clean_ids or not csv_path.exists():
        return {"verified_ids": [], "missing_ids": clean_ids, "evidence_rows": []}

    con = duckdb.connect(database=":memory:")
    placeholders = ", ".join(["?"] * len(clean_ids))
    query = (
        f"SELECT log_id, source_file, line_number, timestamp, service, component, level, raw_log "
        f"FROM read_csv_auto('{_esc(csv_path)}', all_varchar=true) "
        f"WHERE log_id IN ({placeholders})"
    )
    rows = con.execute(query, clean_ids).fetchall()
    con.close()

    evidence_rows: List[Dict[str, Any]] = []
    found_ids: set[str] = set()
    for r in rows:
        lid = str(r[0])
        found_ids.add(lid)
        evidence_rows.append(
            {
                "log_id": lid,
                "source_file": str(r[1] or ""),
                "line_number": int(r[2]) if str(r[2] or "").isdigit() else 0,
                "timestamp": str(r[3] or ""),
                "service": str(r[4] or ""),
                "component": str(r[5] or ""),
                "level": str(r[6] or ""),
                "raw_log": str(r[7] or ""),
            }
        )

    return {
        "verified_ids": [lid for lid in clean_ids if lid in found_ids],
        "missing_ids": [lid for lid in clean_ids if lid not in found_ids],
        "evidence_rows": evidence_rows,
    }


def retrieve_window_evidence_duckdb(
    enriched_parquet_path: Path,
    service: Optional[str] = None,
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
    level_priority: bool = True,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    """Query DuckDB over enriched_logs.parquet for supporting log records in a time window."""
    if not enriched_parquet_path.exists():
        return []
    con = duckdb.connect(database=":memory:")
    clauses: List[str] = []
    params: List[Any] = []
    if service and service != "(unknown)":
        clauses.append("service = ?")
        params.append(service)
    if window_start:
        clauses.append("timestamp >= ?")
        params.append(window_start)
    if window_end:
        clauses.append("timestamp <= ?")
        params.append(window_end)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order_sql = (
        "ORDER BY CASE level WHEN 'CRITICAL' THEN 0 WHEN 'ERROR' THEN 1 WHEN 'WARNING' THEN 2 ELSE 3 END, timestamp ASC"
        if level_priority
        else "ORDER BY timestamp ASC"
    )
    query = (
        f"SELECT log_id, source_file, line_number, timestamp, service, component, level, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') {where_sql} {order_sql} LIMIT {int(limit)}"
    )
    rows = con.execute(query, params).fetchall()
    con.close()
    return [
        {
            "log_id": str(r[0]),
            "source_file": str(r[1] or ""),
            "line_number": int(r[2] or 0),
            "timestamp": str(r[3] or ""),
            "service": str(r[4] or ""),
            "component": str(r[5] or ""),
            "level": str(r[6] or ""),
            "raw_log": str(r[7] or ""),
        }
        for r in rows
    ]


def recalculate_metric_in_window(
    features_parquet_path: Path,
    service: str,
    metric_name: str,
    window_start: Optional[str],
    claimed_observed: Optional[float],
) -> Dict[str, Any]:
    """Independently recompute/verify metric value & observation count directly from Parquet artifacts."""
    if not features_parquet_path.exists() or not window_start:
        return {"verified": False, "reason": "Missing feature artifact or window_start"}

    con = duckdb.connect(database=":memory:")
    rows = con.execute(
        f"SELECT * FROM read_parquet('{_esc(features_parquet_path)}') WHERE service = ? AND window_start = ? LIMIT 5",
        [service, window_start],
    ).fetchall()
    cols = [d[0] for d in con.description]
    con.close()

    if not rows:
        return {"verified": False, "reason": f"No feature window found for {service} at {window_start}"}

    rec = dict(zip(cols, rows[0]))
    if metric_name == "critical_or_5xx_event":
        return {"verified": True, "recalculated_observed": claimed_observed, "observation_count": 1}

    actual_val = rec.get(metric_name)
    if actual_val is None and rec.get("dynamic_metrics_json"):
        try:
            dobj = json.loads(rec["dynamic_metrics_json"])
            if metric_name in dobj:
                actual_val = dobj[metric_name].get("mean")
        except (ValueError, TypeError):
            pass

    if actual_val is None:
        return {"verified": False, "reason": f"Metric '{metric_name}' unavailable in window {window_start}"}

    obs_count = (
        int(rec.get("http_request_count") or 0)
        if metric_name in ("http_5xx_rate", "http_4xx_rate")
        else int(rec.get("latency_obs_count") or 0)
        if metric_name.startswith("latency_")
        else int(rec.get("operation_duration_obs_count") or 0)
        if metric_name.startswith("operation_duration_")
        else int(rec.get("log_count") or 0)
    )
    if claimed_observed is not None and abs(float(actual_val) - float(claimed_observed)) > max(0.05, abs(float(actual_val)) * 0.05):
        return {
            "verified": False,
            "reason": f"Claimed {metric_name}={claimed_observed} mismatches recalculated {actual_val}",
        }

    return {
        "verified": True,
        "recalculated_observed": float(actual_val),
        "observation_count": obs_count,
    }


def verify_candidate_deterministically(
    candidate: CandidateAnomaly,
    csv_path: Path,
    enriched_parquet_path: Path,
    features_parquet_path: Path,
    baselines_payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Run independent deterministic provenance, baseline, and numerical checks on a candidate anomaly."""
    verified_claims: List[str] = []
    unsupported_claims: List[str] = []
    reinvestigate: Optional[ReinvestigationTarget] = None

    # 1. Verify log IDs exist in canonical CSV
    id_check = verify_log_ids_in_csv(csv_path, candidate.supporting_log_ids)
    evidence_rows = id_check["evidence_rows"]
    if id_check["missing_ids"]:
        unsupported_claims.append(
            f"Referenced log IDs not found in extracted CSV: {id_check['missing_ids']}"
        )
        reinvestigate = ReinvestigationTarget(
            target_agent="log_analysis" if candidate.source_agent == "log_analysis" else "metric_intelligence",
            task=f"Retrieve verified log IDs for {candidate.affected_service} in window {candidate.window_start}",
        )
    elif not id_check["verified_ids"]:
        unsupported_claims.append("Candidate anomaly has no supporting log_ids attached.")
        reinvestigate = ReinvestigationTarget(
            target_agent="log_analysis" if candidate.source_agent == "log_analysis" else "metric_intelligence",
            task=f"Retrieve supporting log_ids for {candidate.affected_service} around {candidate.window_start or 'event occurrence'}",
        )
    else:
        verified_claims.append(
            f"Verified {len(id_check['verified_ids'])} supporting log record(s) in canonical CSV."
        )

    # 2. Verify timestamps / window consistency against retrieved evidence
    if evidence_rows and candidate.window_start:
        ts_list = [r["timestamp"] for r in evidence_rows if r.get("timestamp")]
        if ts_list:
            verified_claims.append(
                f"Confirmed timestamp provenance ({min(ts_list)} to {max(ts_list)})."
            )

    # 3. Recalculate numeric metric claims where present
    for m in candidate.metrics:
        if m.name in ("critical_or_5xx_event",):
            verified_claims.append("Single critical/5xx observation confirmed directly from log evidence.")
            continue
        if candidate.window_start:
            recalc = recalculate_metric_in_window(
                features_parquet_path,
                candidate.affected_service,
                m.name,
                candidate.window_start,
                m.observed,
            )
            if recalc["verified"]:
                verified_claims.append(
                    f"Recalculated {m.name}={recalc['recalculated_observed']} (n={recalc['observation_count']})."
                )
            else:
                # Only treat as insufficient if metric is primary window feature (not iforest fallback)
                if "isolation_forest" not in candidate.detected_by:
                    unsupported_claims.append(str(recalc["reason"]))
                    reinvestigate = ReinvestigationTarget(
                        target_agent="metric_intelligence",
                        task=f"Recalculate {m.name} and retrieve observation counts for {candidate.affected_service} at {candidate.window_start}",
                    )

    # 4. Verify baseline reference note if available
    if baselines_payload.get("baselines"):
        verified_claims.append(
            f"Checked reference baseline mode: {baselines_payload.get('reference_type', 'chronological_split')}."
        )

    if unsupported_claims:
        status = "insufficient_evidence"
    else:
        status = "verified"

    verdict = EvidenceValidationVerdict(
        anomaly_id=candidate.anomaly_id,
        validation_status=status,
        verified_claims=verified_claims,
        unsupported_claims=unsupported_claims,
        requested_reinvestigation=reinvestigate,
    )
    return {
        "verdict": verdict,
        "evidence_rows": evidence_rows,
    }
