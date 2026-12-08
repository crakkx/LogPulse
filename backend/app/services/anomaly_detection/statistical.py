"""Statistical anomaly detection (Robust Z-score with zero-MAD fallback, EWMA, trends, and critical single events)."""
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pyarrow.parquet as pq


def robust_z_score(
    observed: float,
    stats: Dict[str, Any],
    min_scale_floor: float = 0.05,
) -> Tuple[float, str]:
    """Compute robust Z-score using MAD, with documented fallback to std / IQR / floor when MAD==0."""
    med = float(stats["median"])
    mad = float(stats["mad"])
    if mad > 1e-9:
        return round(0.6745 * (observed - med) / mad, 4), "mad"
    iqr = float(stats.get("iqr") or 0.0)
    if iqr > 1e-9:
        return round((observed - med) / (iqr / 1.349), 4), "iqr_fallback"
    std = float(stats.get("std") or 0.0)
    if std > 1e-9:
        return round((observed - med) / std, 4), "std_fallback"
    scale = max(min_scale_floor, abs(med) * 0.25)
    return round((observed - med) / scale, 4), "floor_fallback"


def run_statistical_and_trend_detectors(
    features_parquet_path: Path,
    enriched_parquet_path: Path,
    baselines_payload: Dict[str, Any],
    dynamic_metric_names: List[str],
    primary_window_seconds: int = 60,
) -> Dict[str, Any]:
    """Detect statistical spikes, EWMA/trend degradations, and critical single events."""
    rows = pq.read_table(features_parquet_path).to_pylist()
    baselines = baselines_payload.get("baselines", {})

    # Evaluate on non-reference windows when chronological split has enough eval windows; otherwise evaluate all
    eval_rows = [
        r for r in rows
        if int(r["window_seconds"]) == primary_window_seconds and not r.get("in_reference_split")
    ]
    if not eval_rows:
        eval_rows = [r for r in rows if int(r["window_seconds"]) == primary_window_seconds]
    if not eval_rows and rows:
        fallback_win = int(rows[0]["window_seconds"])
        eval_rows = [r for r in rows if int(r["window_seconds"]) == fallback_win]
        primary_window_seconds = fallback_win

    stat_findings: List[Dict[str, Any]] = []
    trend_findings: List[Dict[str, Any]] = []

    monitored_metrics = [
        ("error_rate", "ratio", 0.05, 5, "Error rate spike"),
        ("warning_rate", "ratio", 0.10, 5, "Warning rate spike"),
        ("http_5xx_rate", "ratio", 0.01, 3, "HTTP 5xx error spike"),
        ("http_4xx_rate", "ratio", 0.10, 5, "HTTP 4xx client error spike"),
        ("latency_p95_ms", "ms", 25.0, 5, "Tail latency (P95) increase"),
        ("operation_duration_p95_ms", "ms", 100.0, 3, "Operation duration (P95) increase"),
        ("log_count", "records", 5.0, 1, "Unusual log volume spike"),
    ]

    by_service: Dict[str, List[Dict[str, Any]]] = {}
    for r in sorted(eval_rows, key=lambda x: x["window_start_epoch"]):
        by_service.setdefault(str(r["service"]), []).append(r)

    for svc, svc_rows in by_service.items():
        b_key = f"{svc}::{primary_window_seconds}"
        b_info = baselines.get(b_key, {})
        f_stats = b_info.get("feature_stats", {})
        insufficient_baseline = b_info.get("reference_type") == "insufficient"

        # 1. Per-window Robust Z + Percentile checks
        for r in svc_rows:
            log_ids = json.loads(r.get("sample_log_ids_json") or "[]")
            for metric_col, unit, floor, min_obs, title in monitored_metrics:
                val = r.get(metric_col)
                if val is None:
                    continue
                obs = float(val)
                obs_cnt = (
                    int(r.get("http_request_count") or 0)
                    if metric_col in ("http_5xx_rate", "http_4xx_rate")
                    else int(r.get("latency_obs_count") or 0)
                    if metric_col == "latency_p95_ms"
                    else int(r.get("operation_duration_obs_count") or 0)
                    if metric_col == "operation_duration_p95_ms"
                    else int(r.get("log_count") or 0)
                )
                if obs_cnt < min_obs and not (metric_col == "http_5xx_rate" and obs > 0):
                    continue
                st = f_stats.get(metric_col)
                if not st:
                    # Handle cold-start zero-error baseline cleanly for explicit error/5xx spikes
                    if metric_col == "http_5xx_rate" and obs > 0:
                        stat_findings.append(
                            _make_stat_finding(
                                svc, title, metric_col, unit, 0.0, obs, obs_cnt, 6.0, "cold_start_floor",
                                r["window_start"], r["window_end"], log_ids,
                                insufficient_baseline,
                            )
                        )
                    continue

                z, z_mode = robust_z_score(obs, st, min_scale_floor=floor)
                p99 = float(st.get("p99") or st["max"])
                med = float(st["median"])

                # Guard against noisy small differences on latency/counts
                meaningful_delta = (obs > med * 1.4) if med > 0 else (obs >= floor)
                if z >= 3.5 and meaningful_delta and (obs > p99 or z >= 5.0):
                    stat_findings.append(
                        _make_stat_finding(
                            svc, title, metric_col, unit, med, obs, obs_cnt, z, z_mode,
                            r["window_start"], r["window_end"], log_ids,
                            insufficient_baseline,
                        )
                    )

            # Dynamic numerical metrics
            try:
                dyn_obj = json.loads(r.get("dynamic_metrics_json") or "{}")
            except (ValueError, TypeError):
                dyn_obj = {}
            for dm in dynamic_metric_names:
                if dm not in dyn_obj:
                    continue
                d_obs = float(dyn_obj[dm]["mean"])
                d_cnt = int(dyn_obj[dm]["count"])
                st = f_stats.get(f"dyn_{dm}_mean")
                if not st or d_cnt < 2:
                    continue
                z, z_mode = robust_z_score(d_obs, st, min_scale_floor=max(1.0, abs(float(st["median"])) * 0.2))
                if z >= 3.5 and d_obs > float(st["median"]) * 1.3:
                    stat_findings.append(
                        _make_stat_finding(
                            svc, f"Dynamic metric spike: {dm}", dm, None, float(st["median"]), d_obs, d_cnt, z, z_mode,
                            r["window_start"], r["window_end"], log_ids,
                            insufficient_baseline,
                        )
                    )

        # 2. Rolling trend & EWMA degradation check across windows
        if len(svc_rows) >= 6:
            for metric_col, unit, min_slope in (
                ("latency_p95_ms", "ms", 5.0),
                ("error_rate", "ratio", 0.01),
            ):
                pts = [(idx, float(r[metric_col]), r) for idx, r in enumerate(svc_rows) if r.get(metric_col) is not None]
                if len(pts) < 6:
                    continue
                xs = np.array([p[0] for p in pts], dtype=np.float64)
                ys = np.array([p[1] for p in pts], dtype=np.float64)
                slope = float(np.polyfit(xs, ys, 1)[0])
                # EWMA check on final point vs initial baseline
                alpha = 0.3
                ewma = ys[0]
                for y in ys[1:]:
                    ewma = alpha * y + (1 - alpha) * ewma
                st = f_stats.get(metric_col)
                base_med = float(st["median"]) if st else float(ys[0])
                if slope >= min_slope and ewma > max(base_med * 1.35, base_med + min_slope):
                    last_r = pts[-1][2]
                    trend_findings.append(
                        {
                            "detector": "trend_detector",
                            "service": svc,
                            "metric": metric_col,
                            "unit": unit,
                            "slope_per_window": round(slope, 4),
                            "ewma_latest": round(float(ewma), 4),
                            "baseline": round(base_med, 4),
                            "observed": round(float(ys[-1]), 4),
                            "observation_count": len(pts),
                            "window_start": last_r["window_start"],
                            "window_end": last_r["window_end"],
                            "severity": "medium",
                            "score": round(min(82.0, 50.0 + (ewma - base_med) / max(1e-6, base_med) * 20.0), 2),
                            "supporting_log_ids": json.loads(last_r.get("sample_log_ids_json") or "[]")[:5],
                            "summary": (
                                f"Gradual upward trend detected in {svc} {metric_col} "
                                f"({pts[0][2]['window_start']} to {last_r['window_end']}): "
                                f"slope={slope:.3f}/window, EWMA={ewma:.3f} vs baseline {base_med:.3f}."
                            ),
                        }
                    )

    # 3. Critical single events (HTTP 503, CRITICAL logs) — never suppressed by persistence rules
    critical_singles: List[Dict[str, Any]] = []
    enriched = pq.read_table(enriched_parquet_path).to_pylist()
    for rec in enriched:
        lvl = rec.get("level")
        sc = rec.get("status_code")
        if lvl == "CRITICAL" or (sc is not None and int(sc) >= 500):
            critical_singles.append(
                {
                    "detector": "critical_event_guard",
                    "service": rec.get("service") or "(unknown)",
                    "component": rec.get("component") or "(unknown)",
                    "metric": "critical_or_5xx_event",
                    "unit": "event",
                    "baseline": 0.0,
                    "observed": float(sc) if sc is not None else 1.0,
                    "observation_count": 1,
                    "window_start": rec.get("timestamp") or None,
                    "window_end": rec.get("timestamp") or None,
                    "severity": "critical" if lvl == "CRITICAL" else "high",
                    "score": 88.0 if lvl == "CRITICAL" else 78.0,
                    "supporting_log_ids": [rec["log_id"]],
                    "summary": (
                        f"Critical single observation in {rec.get('service')} ({rec.get('component')}): "
                        f"{'HTTP ' + str(sc) if sc else 'CRITICAL severity'} at {rec.get('timestamp')}."
                    ),
                }
            )
            if len(critical_singles) >= 15:
                break

    return {
        "statistical_findings": sorted(stat_findings, key=lambda x: -x["score"])[:25],
        "trend_findings": sorted(trend_findings, key=lambda x: -x["score"])[:10],
        "critical_single_findings": critical_singles,
        "windows_evaluated": len(eval_rows),
    }


def _make_stat_finding(
    service: str,
    title: str,
    metric: str,
    unit: Optional[str],
    baseline: float,
    observed: float,
    obs_count: int,
    z_score: float,
    z_mode: str,
    window_start: str,
    window_end: str,
    log_ids: List[str],
    insufficient_baseline: bool,
) -> Dict[str, Any]:
    dev_pct = round(((observed - baseline) / baseline) * 100.0, 2) if baseline > 0 else None
    sev = "critical" if z_score >= 8.0 else "high" if z_score >= 5.0 else "medium"
    score = round(min(96.0, 50.0 + min(45.0, z_score * 5.0)), 2)
    return {
        "detector": "statistical_detector",
        "title": title,
        "service": service,
        "metric": metric,
        "unit": unit,
        "baseline": round(baseline, 4),
        "observed": round(observed, 4),
        "deviation_percent": dev_pct,
        "observation_count": obs_count,
        "z_score": z_score,
        "z_mode": z_mode,
        "insufficient_baseline": insufficient_baseline,
        "window_start": window_start,
        "window_end": window_end,
        "severity": sev,
        "score": score,
        "supporting_log_ids": log_ids[:5],
        "summary": (
            f"{title} in {service}: observed {observed:.4g} vs baseline {baseline:.4g} "
            f"(robust z={z_score:.2f} via {z_mode}, n={obs_count})."
        ),
    }
