"""Time-window feature engineering preserving structural missingness and correct HTTP denominators."""
import json
import math
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

TIMEOUT_RE = re.compile(r"\b(?:timeouts?|timed out|time out)\b", re.I)


def _floor_window(ts_str: str, window_seconds: int) -> Optional[Tuple[int, str, str]]:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(ts_str)
        epoch = int(dt.timestamp())
        start_epoch = epoch - (epoch % window_seconds)
        start_iso = datetime.fromtimestamp(start_epoch, tz=dt.tzinfo).isoformat()
        end_iso = datetime.fromtimestamp(start_epoch + window_seconds, tz=dt.tzinfo).isoformat()
        return start_epoch, start_iso, end_iso
    except Exception:
        return None


def _percentile(sorted_vals: List[float], p: float) -> Optional[float]:
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p
    a = int(k)
    b = min(a + 1, len(sorted_vals) - 1)
    return round(sorted_vals[a] + (sorted_vals[b] - sorted_vals[a]) * (k - a), 4)


def build_window_features(
    enriched_parquet_path: Path,
    features_parquet_path: Path,
    window_sizes: List[int],
    dynamic_metric_names: List[str],
) -> Dict[str, Any]:
    """Aggregate enriched log records into per-(service, window_seconds, window_start) features.

    Unavailable measurements (e.g. HTTP error rate when http_request_count == 0, or latency
    when latency_ms has 0 observations) are preserved as `None` (NaN in numeric matrices), NEVER 0.
    """
    table = pq.read_table(enriched_parquet_path)
    records = table.to_pylist()
    if not records:
        _write_features_parquet([], features_parquet_path)
        return {"windows_created": 0, "services": [], "feature_columns": []}

    # Sort chronologically by timestamp if present
    dated_records = [r for r in records if r.get("timestamp")]
    dated_records.sort(key=lambda r: str(r.get("timestamp") or ""))

    all_window_rows: List[Dict[str, Any]] = []
    services_seen: set[str] = set()

    for win_sec in window_sizes:
        buckets: Dict[Tuple[str, int], Dict[str, Any]] = {}
        for r in dated_records:
            floored = _floor_window(str(r.get("timestamp") or ""), win_sec)
            if floored is None:
                continue
            start_epoch, start_iso, end_iso = floored
            svc = str(r.get("service") or "(unknown)")
            services_seen.add(svc)
            key = (svc, start_epoch)
            if key not in buckets:
                buckets[key] = {
                    "service": svc,
                    "dataset": str(r.get("dataset") or ""),
                    "run_id": str(r.get("run_id") or ""),
                    "window_seconds": win_sec,
                    "window_start_epoch": start_epoch,
                    "window_start": start_iso,
                    "window_end": end_iso,
                    "log_ids": [],
                    "in_ref_votes": 0,
                    "in_eval_votes": 0,
                    "log_count": 0,
                    "error_count": 0,
                    "warning_count": 0,
                    "critical_count": 0,
                    "timeout_count": 0,
                    "failure_event_count": 0,
                    "events": set(),
                    "rare_events": 0,
                    "unseen_events": 0,
                    "http_reqs": 0,
                    "http_4xx": 0,
                    "http_5xx": 0,
                    "latencies": [],
                    "op_durations": [],
                    "dyn_vals": defaultdict(list),
                }
            b = buckets[key]
            b["log_count"] += 1
            if len(b["log_ids"]) < 20:
                b["log_ids"].append(str(r.get("log_id") or ""))
            if r.get("in_reference_split"):
                b["in_ref_votes"] += 1
            else:
                b["in_eval_votes"] += 1

            lvl = str(r.get("level") or "UNKNOWN")
            if lvl in ("ERROR", "CRITICAL"):
                b["error_count"] += 1
            if lvl == "WARNING":
                b["warning_count"] += 1
            if lvl == "CRITICAL":
                b["critical_count"] += 1
            if TIMEOUT_RE.search(str(r.get("raw_log") or "")):
                b["timeout_count"] += 1
            if r.get("event_type") == "failure":
                b["failure_event_count"] += 1
            b["events"].add(str(r.get("event_id") or ""))
            if r.get("template_novelty"):
                b["unseen_events"] += 1

            sc = r.get("status_code")
            if sc is not None:
                b["http_reqs"] += 1
                if 400 <= int(sc) < 500:
                    b["http_4xx"] += 1
                elif 500 <= int(sc) < 600:
                    b["http_5xx"] += 1

            lat = r.get("latency_ms")
            if lat is not None and math.isfinite(float(lat)) and float(lat) >= 0:
                b["latencies"].append(float(lat))
            opd = r.get("operation_duration_ms")
            if opd is not None and math.isfinite(float(opd)) and float(opd) >= 0:
                b["op_durations"].append(float(opd))

            if dynamic_metric_names:
                try:
                    attrs = json.loads(r.get("attributes") or "{}")
                    if isinstance(attrs, dict):
                        for dm in dynamic_metric_names:
                            val = attrs.get(dm)
                            if val is not None and not isinstance(val, bool):
                                try:
                                    fv = float(val)
                                    if math.isfinite(fv):
                                        b["dyn_vals"][dm].append(fv)
                                except (ValueError, TypeError):
                                    pass
                except (ValueError, TypeError):
                    pass

        # Compute window-over-window rate of change for dynamic metrics per service
        prev_dyn_means: Dict[Tuple[str, str], float] = {}
        for (_, _), b in sorted(buckets.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            n = b["log_count"]
            lats = sorted(b["latencies"])
            opds = sorted(b["op_durations"])
            http_n = b["http_reqs"]

            row_out: Dict[str, Any] = {
                "dataset": b["dataset"],
                "run_id": b["run_id"],
                "service": b["service"],
                "window_seconds": win_sec,
                "window_start_epoch": b["window_start_epoch"],
                "window_start": b["window_start"],
                "window_end": b["window_end"],
                "in_reference_split": b["in_ref_votes"] >= b["in_eval_votes"],
                "log_count": n,
                "log_rate_per_sec": round(n / win_sec, 4),
                "error_count": b["error_count"],
                "error_rate": round(b["error_count"] / n, 6) if n else None,
                "warning_count": b["warning_count"],
                "warning_rate": round(b["warning_count"] / n, 6) if n else None,
                "critical_count": b["critical_count"],
                "timeout_count": b["timeout_count"],
                "failure_event_count": b["failure_event_count"],
                "unique_event_count": len(b["events"]),
                "unseen_event_count": b["unseen_events"],
                "http_request_count": http_n,
                # Crucial: unavailable when http_request_count == 0, never fake zero
                "http_4xx_rate": round(b["http_4xx"] / http_n, 6) if http_n > 0 else None,
                "http_5xx_rate": round(b["http_5xx"] / http_n, 6) if http_n > 0 else None,
                "latency_obs_count": len(lats),
                "latency_mean_ms": round(sum(lats) / len(lats), 4) if lats else None,
                "latency_p50_ms": _percentile(lats, 0.50),
                "latency_p95_ms": _percentile(lats, 0.95),
                "latency_max_ms": round(max(lats), 4) if lats else None,
                "operation_duration_obs_count": len(opds),
                "operation_duration_mean_ms": round(sum(opds) / len(opds), 4) if opds else None,
                "operation_duration_p95_ms": _percentile(opds, 0.95),
                "dynamic_metrics_json": "{}",
                "sample_log_ids_json": json.dumps(b["log_ids"]),
            }

            dyn_summary: Dict[str, Any] = {}
            for dm in dynamic_metric_names:
                vals = b["dyn_vals"].get(dm, [])
                if vals:
                    mean_v = float(np.mean(vals))
                    prev_v = prev_dyn_means.get((b["service"], dm))
                    roc = round(mean_v - prev_v, 4) if prev_v is not None else None
                    prev_dyn_means[(b["service"], dm)] = mean_v
                    dyn_summary[dm] = {
                        "count": len(vals),
                        "min": round(float(min(vals)), 4),
                        "max": round(float(max(vals)), 4),
                        "mean": round(mean_v, 4),
                        "std": round(float(np.std(vals)), 4) if len(vals) > 1 else 0.0,
                        "p95": _percentile(sorted(vals), 0.95),
                        "rate_of_change": roc,
                    }
            row_out["dynamic_metrics_json"] = json.dumps(dyn_summary)
            all_window_rows.append(row_out)

    _write_features_parquet(all_window_rows, features_parquet_path)
    return {
        "windows_created": len(all_window_rows),
        "services": sorted(services_seen),
        "window_sizes": window_sizes,
        "rows": all_window_rows,
    }


def _write_features_parquet(rows: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = pa.schema(
        [
            ("dataset", pa.string()),
            ("run_id", pa.string()),
            ("service", pa.string()),
            ("window_seconds", pa.int64()),
            ("window_start_epoch", pa.int64()),
            ("window_start", pa.string()),
            ("window_end", pa.string()),
            ("in_reference_split", pa.bool_()),
            ("log_count", pa.int64()),
            ("log_rate_per_sec", pa.float64()),
            ("error_count", pa.int64()),
            ("error_rate", pa.float64()),
            ("warning_count", pa.int64()),
            ("warning_rate", pa.float64()),
            ("critical_count", pa.int64()),
            ("timeout_count", pa.int64()),
            ("failure_event_count", pa.int64()),
            ("unique_event_count", pa.int64()),
            ("unseen_event_count", pa.int64()),
            ("http_request_count", pa.int64()),
            ("http_4xx_rate", pa.float64()),
            ("http_5xx_rate", pa.float64()),
            ("latency_obs_count", pa.int64()),
            ("latency_mean_ms", pa.float64()),
            ("latency_p50_ms", pa.float64()),
            ("latency_p95_ms", pa.float64()),
            ("latency_max_ms", pa.float64()),
            ("operation_duration_obs_count", pa.int64()),
            ("operation_duration_mean_ms", pa.float64()),
            ("operation_duration_p95_ms", pa.float64()),
            ("dynamic_metrics_json", pa.string()),
            ("sample_log_ids_json", pa.string()),
        ]
    )
    table = pa.Table.from_pylist(rows, schema=schema) if rows else pa.Table.from_pylist([], schema=schema)
    pq.write_table(table, path)
