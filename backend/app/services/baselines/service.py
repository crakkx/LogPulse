"""Chronological and explicit-reference baseline modeling per (dataset, service, window_seconds)."""
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pyarrow.parquet as pq

BASE_METRICS = [
    "log_count",
    "log_rate_per_sec",
    "error_count",
    "error_rate",
    "warning_count",
    "warning_rate",
    "critical_count",
    "timeout_count",
    "failure_event_count",
    "unique_event_count",
    "http_4xx_rate",
    "http_5xx_rate",
    "latency_mean_ms",
    "latency_p50_ms",
    "latency_p95_ms",
    "latency_max_ms",
    "operation_duration_mean_ms",
    "operation_duration_p95_ms",
]


def _compute_stat_summary(values: List[float], total_windows: int) -> Optional[Dict[str, Any]]:
    if not values:
        return None
    arr = np.asarray(values, dtype=np.float64)
    med = float(np.median(arr))
    mad = float(np.median(np.abs(arr - med)))
    q25, q75 = float(np.percentile(arr, 25)), float(np.percentile(arr, 75))
    return {
        "valid_count": len(values),
        "availability_pct": round(100.0 * len(values) / max(1, total_windows), 2),
        "median": round(med, 4),
        "mad": round(mad, 4),
        "mean": round(float(np.mean(arr)), 4),
        "std": round(float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0, 4),
        "iqr": round(q75 - q25, 4),
        "p50": round(med, 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "p99": round(float(np.percentile(arr, 99)), 4),
        "min": round(float(np.min(arr)), 4),
        "max": round(float(np.max(arr)), 4),
    }


def build_baselines(
    features_parquet_path: Path,
    baselines_json_path: Path,
    dynamic_metric_names: List[str],
    external_reference_parquet_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compute reference baseline statistics strictly from reference windows (never leakage from eval)."""
    eval_table = pq.read_table(features_parquet_path)
    eval_rows = eval_table.to_pylist()

    if external_reference_parquet_path and external_reference_parquet_path.exists():
        ref_source_rows = pq.read_table(external_reference_parquet_path).to_pylist()
        reference_type = "explicit_reference_run"
    else:
        ref_source_rows = [r for r in eval_rows if r.get("in_reference_split")]
        reference_type = "chronological_split"

    grouped_ref: Dict[Tuple[str, int], List[Dict[str, Any]]] = defaultdict(list)
    for r in ref_source_rows:
        grouped_ref[(str(r["service"]), int(r["window_seconds"]))].append(r)

    # Also ensure every (service, window_seconds) in eval_rows gets an entry (handling cold-start)
    all_keys = set(grouped_ref.keys()) | {
        (str(r["service"]), int(r["window_seconds"])) for r in eval_rows
    }

    baselines: Dict[str, Dict[str, Any]] = {}
    for svc, win_sec in sorted(all_keys):
        ref_rows = sorted(grouped_ref.get((svc, win_sec), []), key=lambda x: x["window_start_epoch"])
        limitations: List[str] = []
        eff_type = reference_type
        if len(ref_rows) < 4:
            eff_type = "insufficient"
            limitations.append(
                f"Insufficient historical reference windows ({len(ref_rows)} < 4) for {svc} @ {win_sec}s; "
                "statistical deviations should be interpreted cautiously."
            )

        feature_stats: Dict[str, Any] = {}
        for col in BASE_METRICS:
            vals = [float(r[col]) for r in ref_rows if r.get(col) is not None]
            stat = _compute_stat_summary(vals, len(ref_rows))
            if stat is not None:
                feature_stats[col] = stat

        for dm in dynamic_metric_names:
            for agg_key in ("mean", "max", "p95"):
                vals = []
                for r in ref_rows:
                    try:
                        dobj = json.loads(r.get("dynamic_metrics_json") or "{}")
                        if dm in dobj and dobj[dm].get(agg_key) is not None:
                            vals.append(float(dobj[dm][agg_key]))
                    except (ValueError, TypeError):
                        pass
                stat = _compute_stat_summary(vals, len(ref_rows))
                if stat is not None:
                    feature_stats[f"dyn_{dm}_{agg_key}"] = stat

        err_windows = sum(1 for r in ref_rows if (r.get("error_count") or 0) > 0)
        if ref_rows and (err_windows / len(ref_rows)) > 0.25:
            limitations.append(
                f"Reference baseline for {svc} contains errors in {err_windows}/{len(ref_rows)} windows; "
                "chronological reference split is not guaranteed fault-free."
            )

        key_str = f"{svc}::{win_sec}"
        baselines[key_str] = {
            "service": svc,
            "window_seconds": win_sec,
            "reference_type": eff_type,
            "window_count": len(ref_rows),
            "reference_period_start": ref_rows[0]["window_start"] if ref_rows else None,
            "reference_period_end": ref_rows[-1]["window_end"] if ref_rows else None,
            "feature_stats": feature_stats,
            "limitations": limitations,
        }

    out_payload = {
        "reference_type": reference_type,
        "baselines": baselines,
    }
    baselines_json_path.parent.mkdir(parents=True, exist_ok=True)
    baselines_json_path.write_text(json.dumps(out_payload, indent=2), encoding="utf-8")
    return out_payload
