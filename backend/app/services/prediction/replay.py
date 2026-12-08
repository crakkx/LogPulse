"""Post-cutoff replay outcome verifier executed ONLY after predictions are persisted."""
from pathlib import Path
from typing import Any, Dict, List

import duckdb

from app.services.prediction.forecasting import _esc


def evaluate_replay_outcomes(
    full_csv_path: Path,
    cutoff_timestamp: str,
    predictions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Observe subsequent post-cutoff errors/5xx without ever exposing them during inference."""
    if not full_csv_path.exists() or not cutoff_timestamp:
        return predictions

    con = duckdb.connect(database=":memory:")
    post_rows = con.execute(
        f"SELECT log_id, timestamp, service, level, status_code, latency_ms, raw_log "
        f"FROM read_csv_auto('{_esc(full_csv_path)}', all_varchar=true) "
        "WHERE timestamp > ? ORDER BY timestamp ASC LIMIT 5000",
        [cutoff_timestamp],
    ).fetchall()
    con.close()

    by_svc_faults: Dict[str, List[Dict[str, Any]]] = {}
    for lid, ts, svc, lvl, sc, lat, raw in post_rows:
        svc_s = str(svc or "unknown")
        sc_int = int(sc) if str(sc or "").isdigit() else None
        is_fault = str(lvl or "") in ("ERROR", "CRITICAL") or (sc_int is not None and sc_int >= 500)
        if is_fault:
            by_svc_faults.setdefault(svc_s, []).append(
                {"log_id": str(lid), "timestamp": str(ts), "level": str(lvl), "status_code": sc_int}
            )

    from datetime import datetime

    try:
        cutoff_dt = datetime.fromisoformat(cutoff_timestamp)
    except Exception:
        cutoff_dt = None

    updated: List[Dict[str, Any]] = []
    for pred in predictions:
        svc = pred["affected_service"]
        faults = by_svc_faults.get(svc, [])
        first_fault = faults[0] if faults else None
        lead_min = None
        if first_fault and cutoff_dt:
            try:
                fdt = datetime.fromisoformat(first_fault["timestamp"])
                if (fdt.tzinfo is None) != (cutoff_dt.tzinfo is None):
                    fdt = fdt.replace(tzinfo=None)
                    cdt = cutoff_dt.replace(tzinfo=None)
                else:
                    cdt = cutoff_dt
                lead_min = round((fdt - cdt).total_seconds() / 60.0, 2)
            except Exception:
                pass
        outcome = {
            "cutoff_timestamp": cutoff_timestamp,
            "post_cutoff_fault_count": len(faults),
            "subsequent_incident_observed": len(faults) > 0,
            "first_subsequent_fault_timestamp": first_fault["timestamp"] if first_fault else None,
            "actual_lead_time_minutes": lead_min,
            "sample_subsequent_log_ids": [f["log_id"] for f in faults[:5]],
        }
        updated.append({**pred, "replay_actual_outcome": outcome})
    return updated
