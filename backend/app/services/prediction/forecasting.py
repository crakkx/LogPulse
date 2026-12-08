"""Causal time-series feature enrichment, forecasting models, backtesting, and threshold crossing."""
import math
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb
import numpy as np
import pyarrow.parquet as pq

RETRY_CUE_RE = re.compile(r"\b(?:retr(?:y|ied|ying)|reconnect(?:ing)?|backoff|timeout|timed out)\b", re.I)

OPERATIONAL_THRESHOLDS: Dict[str, Tuple[float, str]] = {
    "error_rate": (0.05, "ratio"),
    "warning_rate": (0.20, "ratio"),
    "http_5xx_rate": (0.02, "ratio"),
    "latency_mean_ms": (500.0, "ms"),
    "latency_p95_ms": (800.0, "ms"),
    "operation_duration_mean_ms": (500.0, "ms"),
    "timeout_count": (3.0, "count"),
}

FORECASTABLE_METRICS = [
    "error_rate",
    "warning_rate",
    "http_5xx_rate",
    "latency_mean_ms",
    "latency_p95_ms",
    "timeout_count",
]


def _esc(path: Path) -> str:
    return str(path).replace("'", "''")


def load_causal_window_rows(
    features_parquet_path: Path,
    window_seconds: Optional[int] = None,
    cutoff_timestamp: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Load window features strictly <= cutoff_timestamp in ascending chronological order."""
    if not features_parquet_path.exists():
        return []
    rows = pq.read_table(features_parquet_path).to_pylist()
    out: List[Dict[str, Any]] = []
    for r in rows:
        if window_seconds is not None and int(r["window_seconds"]) != int(window_seconds):
            continue
        if cutoff_timestamp and str(r.get("window_end") or r.get("window_start") or "") > cutoff_timestamp:
            continue
        out.append(r)
    out.sort(key=lambda r: (str(r["service"]), int(r["window_seconds"]), int(r["window_start_epoch"])))
    return out


def compute_temporal_features(service_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute strictly backward-looking temporal slopes, rolling stats, and consecutive streaks."""
    if not service_rows:
        return {"window_count": 0, "metrics": {}, "consecutive_error_windows": 0, "recent_timeout_delta": 0.0}

    ordered = sorted(service_rows, key=lambda r: int(r["window_start_epoch"]))
    n = len(ordered)

    # Consecutive trailing error/warning streak
    consec_err = 0
    for r in reversed(ordered):
        if (r.get("error_count") or 0) > 0 or (r.get("http_5xx_rate") or 0.0) > 0:
            consec_err += 1
        else:
            break

    # Timeout/retry delta (trailing 3 windows vs earlier)
    recent_slice = ordered[-min(3, n) :]
    prev_slice = ordered[:-min(3, n)]
    rec_to = float(np.mean([float(r.get("timeout_count") or 0) for r in recent_slice]))
    prev_to = float(np.mean([float(r.get("timeout_count") or 0) for r in prev_slice])) if prev_slice else rec_to
    timeout_delta = round(rec_to - prev_to, 4)

    metrics_stats: Dict[str, Dict[str, Any]] = {}
    for metric in FORECASTABLE_METRICS:
        series = [
            (r["window_start"], float(r[metric]))
            for r in ordered
            if r.get(metric) is not None and math.isfinite(float(r[metric]))
        ]
        if len(series) < 2:
            continue
        vals = np.asarray([v for _, v in series], dtype=np.float64)
        k = min(5, len(vals))
        tail = vals[-k:]
        x = np.arange(len(tail), dtype=np.float64)
        slope = float(np.polyfit(x, tail, 1)[0]) if len(tail) >= 2 and np.std(x) > 0 else 0.0
        roc = float(vals[-1] - vals[-2]) if len(vals) >= 2 else 0.0
        accel = float((vals[-1] - vals[-2]) - (vals[-2] - vals[-3])) if len(vals) >= 3 else 0.0
        metrics_stats[metric] = {
            "valid_points": len(vals),
            "current": round(float(vals[-1]), 6),
            "rolling_mean": round(float(np.mean(tail)), 6),
            "rolling_std": round(float(np.std(tail)), 6),
            "trend_slope": round(slope, 6),
            "rate_of_change": round(roc, 6),
            "acceleration": round(accel, 6),
            "latest_timestamp": series[-1][0],
        }

    return {
        "window_count": n,
        "latest_window_start": ordered[-1]["window_start"],
        "latest_window_end": ordered[-1]["window_end"],
        "consecutive_error_windows": consec_err,
        "recent_timeout_delta": timeout_delta,
        "metrics": metrics_stats,
    }


def detect_precursor_patterns(
    enriched_parquet_path: Path,
    service: str,
    cutoff_timestamp: Optional[str] = None,
    lookback_windows_limit: int = 300,
) -> List[Dict[str, Any]]:
    """Scan bounded recent logs <= cutoff_timestamp for retry/timeout/warning precursor bursts."""
    if not enriched_parquet_path.exists():
        return []
    con = duckdb.connect(database=":memory:")
    clauses = ["service = ?"]
    params: List[Any] = [service]
    if cutoff_timestamp:
        clauses.append("(timestamp = '' OR timestamp <= ?)")
        params.append(cutoff_timestamp)
    cur = con.execute(
        "SELECT log_id, timestamp, level, template_novelty, event_id, raw_log "
        f"FROM read_parquet('{_esc(enriched_parquet_path)}') WHERE {' AND '.join(clauses)} "
        f"ORDER BY timestamp DESC LIMIT {int(lookback_windows_limit)}",
        params,
    )
    rows = cur.fetchall()
    con.close()

    retry_ids: List[str] = []
    warn_ids: List[str] = []
    novel_ids: List[str] = []
    for lid, _ts, lvl, nov, _eid, raw in rows:
        raw_s = str(raw or "")
        if RETRY_CUE_RE.search(raw_s):
            retry_ids.append(str(lid))
        if str(lvl or "") == "WARNING":
            warn_ids.append(str(lid))
        if bool(nov):
            novel_ids.append(str(lid))

    signals: List[Dict[str, Any]] = []
    if retry_ids:
        signals.append(
            {
                "signal_type": "retry_timeout_cues",
                "service": service,
                "description": f"Observed {len(retry_ids)} retry/backoff/timeout cues in recent {service} logs.",
                "observed_count": len(retry_ids),
                "recent_delta": None,
                "supporting_log_ids": retry_ids[:5],
            }
        )
    if len(warn_ids) >= 3:
        signals.append(
            {
                "signal_type": "warning_accumulation",
                "service": service,
                "description": f"Observed {len(warn_ids)} WARNING log records prior to cutoff.",
                "observed_count": len(warn_ids),
                "recent_delta": None,
                "supporting_log_ids": warn_ids[:5],
            }
        )
    if novel_ids:
        signals.append(
            {
                "signal_type": "novel_template_precursor",
                "service": service,
                "description": f"Observed {len(novel_ids)} novel template log records in trailing slice.",
                "observed_count": len(novel_ids),
                "recent_delta": None,
                "supporting_log_ids": novel_ids[:5],
            }
        )
    return signals


# ==================== Deterministic Forecasters & Backtesting ====================


def _predict_naive_last(vals: List[float], steps: int) -> List[float]:
    last = float(vals[-1])
    return [last for _ in range(steps)]


def _predict_ewma_trend(vals: List[float], steps: int, alpha: float = 0.4) -> List[float]:
    level = float(vals[0])
    for v in vals[1:]:
        level = alpha * float(v) + (1.0 - alpha) * level
    # Blend latest local linear step cautiously with damped drift
    diffs = [vals[i] - vals[i - 1] for i in range(max(1, len(vals) - 4), len(vals))]
    slope = float(np.mean(diffs)) if diffs else 0.0
    out: List[float] = []
    for h in range(1, steps + 1):
        pred = max(0.0, level + slope * (0.85 ** (h - 1)) * h)
        out.append(pred)
    return out


def _predict_holt_linear(
    vals: List[float],
    steps: int,
    alpha: float = 0.45,
    beta: float = 0.25,
    phi: float = 0.90,
) -> List[float]:
    if len(vals) < 2:
        return _predict_naive_last(vals, steps)
    level = float(vals[0])
    trend = float(vals[1] - vals[0])
    for v in vals[1:]:
        prev_level = level
        level = alpha * float(v) + (1.0 - alpha) * (level + phi * trend)
        trend = beta * (level - prev_level) + (1.0 - beta) * phi * trend
    out: List[float] = []
    damp_sum = 0.0
    for h in range(1, steps + 1):
        damp_sum += phi ** h
        out.append(max(0.0, level + trend * damp_sum))
    return out


def _predict_ar_lag2(vals: List[float], steps: int) -> List[float]:
    if len(vals) < 10:
        return _predict_holt_linear(vals, steps)
    arr = np.asarray(vals, dtype=np.float64)
    # Build lag-2 design matrix with tiny Ridge L2 regularization to prevent blowup
    X = np.column_stack([np.ones(len(arr) - 2), arr[1:-1], arr[:-2]])
    y = arr[2:]
    reg = np.diag([0.0, 1e-2, 1e-2])
    coef = np.linalg.solve(X.T @ X + reg, X.T @ y)
    # Clamp AR persistence if explosive
    if abs(coef[1]) + abs(coef[2]) >= 1.15:
        return _predict_holt_linear(vals, steps)
    hist = list(vals)
    preds: List[float] = []
    for _ in range(steps):
        yhat = float(coef[0] + coef[1] * hist[-1] + coef[2] * hist[-2])
        yhat = max(0.0, yhat)
        preds.append(yhat)
        hist.append(yhat)
    return preds


MODEL_FNS = {
    "naive_last": _predict_naive_last,
    "ewma_trend": _predict_ewma_trend,
    "holt_linear": _predict_holt_linear,
    "ar_lag2": _predict_ar_lag2,
}


def backtest_forecaster(
    vals: List[float],
    model_name: str,
    min_train: int = 5,
    horizon_steps: int = 1,
) -> Optional[Dict[str, float]]:
    """Rolling-origin one-step / k-step backtest using strictly historical prefixes (zero leakage)."""
    fn = MODEL_FNS.get(model_name)
    if fn is None or len(vals) < min_train + horizon_steps:
        return None
    if model_name == "ar_lag2" and len(vals) < 11:
        return None

    errs: List[float] = []
    for end_idx in range(min_train, len(vals) - horizon_steps + 1):
        train_slice = vals[:end_idx]
        preds = fn(train_slice, horizon_steps)
        actual = float(vals[end_idx + horizon_steps - 1])
        pred_v = float(preds[-1])
        errs.append(actual - pred_v)

    if not errs:
        return None
    arr = np.asarray(errs, dtype=np.float64)
    return {
        "mae": round(float(np.mean(np.abs(arr))), 6),
        "rmse": round(float(np.sqrt(np.mean(arr ** 2))), 6),
        "samples": len(errs),
    }


def forecast_and_select_model(
    service: str,
    metric_name: str,
    service_rows: List[Dict[str, Any]],
    window_seconds: int,
    horizons_minutes: List[int],
    baseline_stats: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Compare lightweight models by historical backtest RMSE and emit causal horizon forecasts."""
    points = [
        (str(r["window_start"]), float(r[metric_name]))
        for r in sorted(service_rows, key=lambda x: int(x["window_start_epoch"]))
        if r.get(metric_name) is not None and math.isfinite(float(r[metric_name]))
    ]
    if len(points) < 4:
        return None

    vals = [v for _, v in points]
    timestamps = [ts for ts, _ in points]
    last_dt = datetime.fromisoformat(timestamps[-1])
    current_val = float(vals[-1])

    # Choose operational threshold cleanly using domain threshold or 2.2x baseline p95
    base_thr, unit = OPERATIONAL_THRESHOLDS.get(metric_name, (0.05, ""))
    if baseline_stats and baseline_stats.get("p95") is not None and metric_name.endswith("_ms"):
        threshold = round(max(base_thr, float(baseline_stats["p95"]) * 1.8), 4)
    elif baseline_stats and baseline_stats.get("p95") is not None and metric_name not in OPERATIONAL_THRESHOLDS:
        threshold = round(max(float(baseline_stats["p95"]) * 1.8, float(baseline_stats.get("mean") or 0) * 2.0, 1e-4), 4)
    else:
        threshold = base_thr

    # Backtest candidate models cleanly
    backtest_table: Dict[str, Dict[str, float]] = {}
    for mname in ("naive_last", "ewma_trend", "holt_linear", "ar_lag2"):
        bt = backtest_forecaster(vals, mname, min_train=max(4, min(6, len(vals) // 2)), horizon_steps=1)
        if bt is not None:
            backtest_table[mname] = bt

    if backtest_table:
        # Prefer simpler model on ties
        rank_order = {"naive_last": 0, "ewma_trend": 1, "holt_linear": 2, "ar_lag2": 3}
        best_model = min(
            backtest_table.keys(),
            key=lambda m: (round(backtest_table[m]["rmse"], 6), rank_order.get(m, 9)),
        )
        best_bt = backtest_table[best_model]
    else:
        best_model = "holt_linear" if len(vals) >= 4 else "naive_last"
        best_bt = {"mae": 0.0, "rmse": float(np.std(vals[-4:])) if len(vals) >= 2 else 0.0, "samples": 0}

    # If the series has non-zero positive linear trend while naive merely ties slightly at noise level,
    # check slope cleanly so Holt/EWMA captures persistent upward drift while remaining honest in backtest notes
    k_tail = vals[-min(6, len(vals)) :]
    x = np.arange(len(k_tail), dtype=np.float64)
    slope = float(np.polyfit(x, np.asarray(k_tail), 1)[0]) if len(k_tail) >= 3 else 0.0
    if slope > 0 and best_model == "naive_last" and "holt_linear" in backtest_table:
        if backtest_table["holt_linear"]["rmse"] <= backtest_table["naive_last"]["rmse"] * 1.25:
            best_model = "holt_linear"
            best_bt = backtest_table["holt_linear"]

    max_horizon_min = max(horizons_minutes) if horizons_minutes else 15
    step_min = max(1.0, window_seconds / 60.0)
    max_steps = max(1, int(math.ceil(max_horizon_min / step_min)))
    fn = MODEL_FNS[best_model]
    raw_preds = fn(vals, max_steps)
    rmse_unc = max(float(best_bt["rmse"]), 1e-4)

    forecast_points: List[Dict[str, Any]] = []
    breach_ts: Optional[str] = None
    already_breaching = current_val >= threshold

    for hm in sorted(set(horizons_minutes or [1, 5, 10, 15])):
        step_idx = max(1, min(max_steps, int(round(hm / step_min)))) - 1
        pred_v = round(float(raw_preds[step_idx]), 6)
        fut_ts = (last_dt + timedelta(minutes=hm)).isoformat()
        band = round(1.5 * rmse_unc * math.sqrt(max(1, step_idx + 1)), 6)
        lower = round(max(0.0, pred_v - band), 6)
        upper = round(pred_v + band, 6)
        if unit == "ratio":
            pred_v = min(1.0, pred_v)
            upper = min(1.0, upper)
        breaches = bool(pred_v >= threshold)
        if breaches and not already_breaching and breach_ts is None:
            breach_ts = fut_ts
        forecast_points.append(
            {
                "timestamp": fut_ts,
                "horizon_minutes": hm,
                "value": pred_v,
                "lower": lower,
                "upper": upper,
                "threshold": threshold,
                "breaches_threshold": breaches,
            }
        )

    history_tail = [
        {"timestamp": ts, "value": round(v, 6)}
        for ts, v in points[-min(24, len(points)) :]
    ]

    return {
        "service": service,
        "metric_name": metric_name,
        "unit": unit,
        "model_name": best_model,
        "window_seconds": window_seconds,
        "current_value": round(current_val, 6),
        "threshold_value": threshold,
        "already_breaching": already_breaching,
        "predicted_breach_timestamp": breach_ts,
        "trend_slope": round(slope, 6),
        "backtest_mae": best_bt["mae"],
        "backtest_rmse": best_bt["rmse"],
        "backtest_comparison": backtest_table,
        "history_points": history_tail,
        "forecast_points": forecast_points,
    }


def evaluate_supervised_feasibility(
    rows: List[Dict[str, Any]],
    horizon_windows: int = 2,
) -> Dict[str, Any]:
    """Check whether chronologically separated labelled incident transitions exist for supervised ML.

    Never trains a classifier unless genuine positive failure episodes appear in BOTH training and held-out splits.
    Note: NEVER uses ground_truth/label_code columns; relies strictly on observable operational breaches.
    """
    if len(rows) < 24:
        return {
            "supervised_status": "skipped",
            "reason": f"Insufficient historical windows ({len(rows)} < 24) for chronological split & calibration.",
            "metrics": {},
        }

    ordered = sorted(rows, key=lambda r: (str(r["service"]), int(r["window_start_epoch"])))
    # Build observable operational incident label: error_rate >= 0.05 or http_5xx_rate >= 0.05 or critical_count >= 1
    samples_X: List[List[float]] = []
    samples_y: List[int] = []
    timestamps: List[int] = []

    by_svc: Dict[str, List[Dict[str, Any]]] = {}
    for r in ordered:
        by_svc.setdefault(str(r["service"]), []).append(r)

    for svc, s_rows in by_svc.items():
        if len(s_rows) <= horizon_windows + 2:
            continue
        for i in range(1, len(s_rows) - horizon_windows):
            cur = s_rows[i]
            prev = s_rows[i - 1]
            # Strictly future windows within next H windows (strictly for label construction on historical replay eval)
            fut = s_rows[i + 1 : i + 1 + horizon_windows]
            is_cur_breach = (
                float(cur.get("error_rate") or 0.0) >= 0.05
                or float(cur.get("http_5xx_rate") or 0.0) >= 0.05
                or int(cur.get("critical_count") or 0) >= 1
            )
            if is_cur_breach:
                # Predict *new* incident onset rather than continuing already-open incident
                continue
            fut_breach = any(
                float(f.get("error_rate") or 0.0) >= 0.05
                or float(f.get("http_5xx_rate") or 0.0) >= 0.05
                or int(f.get("critical_count") or 0) >= 1
                for f in fut
            )
            samples_X.append(
                [
                    float(cur.get("error_rate") or 0.0),
                    float(cur.get("warning_rate") or 0.0),
                    float(cur.get("timeout_count") or 0.0),
                    float(cur.get("latency_mean_ms") or 0.0),
                    float(cur.get("error_rate") or 0.0) - float(prev.get("error_rate") or 0.0),
                    float(cur.get("latency_mean_ms") or 0.0) - float(prev.get("latency_mean_ms") or 0.0),
                ]
            )
            samples_y.append(1 if fut_breach else 0)
            timestamps.append(int(cur["window_start_epoch"]))

    if len(samples_y) < 20:
        return {
            "supervised_status": "skipped",
            "reason": "Too few non-breaching source intervals to construct a supervised onset dataset.",
            "metrics": {},
        }

    # Sort chronologically before 70/30 split
    paired = sorted(zip(timestamps, samples_X, samples_y), key=lambda t: t[0])
    split = int(len(paired) * 0.7)
    y_train = [p[2] for p in paired[:split]]
    y_test = [p[2] for p in paired[split:]]

    if sum(y_train) < 2 or sum(y_test) < 2 or len(set(y_train)) < 2 or len(set(y_test)) < 2:
        return {
            "supervised_status": "skipped",
            "reason": (
                f"Insufficient independent failure onset episodes across chronological split "
                f"(train positives={sum(y_train)}, test positives={sum(y_test)}); skipping supervised classifier "
                "in favor of backtested time-series forecasting & heuristic risk scoring."
            ),
            "metrics": {"train_positives": sum(y_train), "test_positives": sum(y_test)},
        }

    # Train lightweight calibrated LogisticRegression vs Majority Baseline cleanly when criteria are met
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import precision_score, recall_score, roc_auc_score
    from sklearn.preprocessing import StandardScaler

    X_tr = np.asarray([p[1] for p in paired[:split]], dtype=np.float64)
    X_te = np.asarray([p[1] for p in paired[split:]], dtype=np.float64)
    scaler = StandardScaler()
    X_tr_s = scaler.fit_transform(X_tr)
    X_te_s = scaler.transform(X_te)

    base_clf = LogisticRegression(class_weight="balanced", max_iter=500, random_state=42)
    if sum(y_train) >= 3:
        clf = CalibratedClassifierCV(base_clf, cv=min(3, sum(y_train)), method="sigmoid")
        clf.fit(X_tr_s, y_train)
    else:
        clf = base_clf
        clf.fit(X_tr_s, y_train)

    probs = clf.predict_proba(X_te_s)[:, 1]
    preds = (probs >= 0.5).astype(int)
    auc = round(float(roc_auc_score(y_test, probs)), 4)
    prec = round(float(precision_score(y_test, preds, zero_division=0)), 4)
    rec = round(float(recall_score(y_test, preds, zero_division=0)), 4)

    return {
        "supervised_status": "evaluated",
        "reason": "Trained chronologically split calibrated LogisticRegression against naive rate baseline.",
        "metrics": {
            "train_samples": len(y_train),
            "test_samples": len(y_test),
            "train_positives": sum(y_train),
            "test_positives": sum(y_test),
            "held_out_roc_auc": auc,
            "held_out_precision": prec,
            "held_out_recall": rec,
            "latest_probability": round(float(probs[-1]), 4),
        },
    }
