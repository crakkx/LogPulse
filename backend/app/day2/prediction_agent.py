"""Prediction Agent — emerging risks, forecast threshold breaches and (when data allows) supervised
incident prediction. Everything uses only data up to the prediction cutoff.

Three approaches, combined:
  A. Forecasting: naive / EWMA / Holt per service metric, chosen by backtest MAE, with an
     uncertainty band; flags forecast threshold breaches over 1/5/10/15-minute horizons.
  B. Supervised (XGBoost): "will a new anomaly occur within the next H minutes?" Trained only when
     enough labelled history exists (dataset failure labels preferred; Day 1 detections otherwise,
     flagged as not independent). Chronological split, compared with a persistence baseline, and
     only used for risk if it beats that baseline. Otherwise skipped with the reason.
  C. Heuristic risk score (0-100, NOT a probability) from persistence, error trend, forecast
     proximity, latency, timeouts and co-occurring anomalies in other services.

Prediction types are kept distinct: ongoing_incident (already happening, not a prediction),
forecast_threshold_breach, emerging_risk, predicted_incident. The agent abstains when history is
insufficient.
"""
import json
import math
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sklearn.ensemble import RandomForestClassifier

try:  # XGBoost is the primary model; RandomForest is only a fallback if the package is missing.
    from xgboost import XGBClassifier

    HAS_XGBOOST = True
except ImportError:  # pragma: no cover - depends on the environment
    XGBClassifier = None  # type: ignore[assignment]
    HAS_XGBOOST = False
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score

from app.day2.artifacts import Day1Run, from_epoch, to_epoch
from app.day2.forecasting import MIN_POINTS, select_and_forecast

BASE_FEATURES = [
    "log_count",
    "log_rate_per_sec",
    "error_count",
    "error_rate",
    "warning_rate",
    "critical_count",
    "timeout_count",
    "failure_event_count",
    "unique_event_count",
    "unseen_event_count",
    "http_4xx_rate",
    "http_5xx_rate",
    "latency_mean_ms",
    "latency_p95_ms",
    "operation_duration_p95_ms",
]
DELTA_FEATURES = ["error_rate", "log_count", "warning_rate", "latency_p95_ms", "unseen_event_count"]
FRIENDLY = {
    "log_count": "log volume",
    "log_rate_per_sec": "log rate",
    "error_count": "error count",
    "error_rate": "error rate",
    "warning_rate": "warning rate",
    "critical_count": "critical events",
    "timeout_count": "timeouts",
    "failure_event_count": "failure events",
    "unique_event_count": "distinct event types",
    "unseen_event_count": "never-seen event types",
    "http_4xx_rate": "HTTP 4xx rate",
    "http_5xx_rate": "HTTP 5xx rate",
    "latency_mean_ms": "mean latency (ms)",
    "latency_p95_ms": "p95 latency (ms)",
    "operation_duration_p95_ms": "p95 operation duration (ms)",
}
SEV_FACTOR = {"critical": 1.0, "high": 0.9, "medium": 0.75, "low": 0.6}
SEV_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def _num(v: Any) -> float:
    if v is None:
        return math.nan
    try:
        f = float(v)
    except (TypeError, ValueError):
        return math.nan
    return f if math.isfinite(f) else math.nan


def _friendly(name: str) -> str:
    if name.startswith("delta:"):
        return f"change in {_friendly(name[6:])}"
    if name.startswith("rollmean3:"):
        return f"3-window average {_friendly(name[10:])}"
    if name.startswith("dyn:"):
        return name[4:].replace("_", " ")
    if name.startswith("service="):
        return f"service is {name[8:]}"
    return FRIENDLY.get(name, name.replace("_", " "))


def _build_rows(run: Day1Run, window_seconds: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    """One row per (service, window) at the chosen window size, with numeric features."""
    rows = [r for r in run.window_rows if int(r.get("window_seconds") or 0) == window_seconds]
    dyn_counts: Dict[str, int] = defaultdict(int)
    parsed_dyn: List[Dict[str, float]] = []
    for r in rows:
        d: Dict[str, float] = {}
        try:
            raw = json.loads(r.get("dynamic_metrics_json") or "{}")
        except ValueError:
            raw = {}
        for k, v in (raw or {}).items():
            val = v.get("mean") if isinstance(v, dict) else v
            f = _num(val)
            if not math.isnan(f):
                d[f"dyn:{k}"] = f
                dyn_counts[f"dyn:{k}"] += 1
        parsed_dyn.append(d)
    dyn_keep = sorted(k for k, c in dyn_counts.items() if c >= max(3, 0.1 * len(rows)))[:10]

    by_service: Dict[str, List[Tuple[Dict[str, Any], Dict[str, float]]]] = defaultdict(list)
    for r, d in zip(rows, parsed_dyn):
        ep = to_epoch(r.get("window_start"))
        if ep is None:
            continue
        by_service[str(r.get("service") or "(none)")].append(({**r, "_epoch": ep}, d))

    out: List[Dict[str, Any]] = []
    for service, items in by_service.items():
        items.sort(key=lambda x: x[0]["_epoch"])
        hist: List[Dict[str, float]] = []
        for r, d in items:
            feats: Dict[str, float] = {f: _num(r.get(f)) for f in BASE_FEATURES}
            for k in dyn_keep:
                feats[k] = d.get(k, math.nan)
            prev = hist[-1] if hist else None
            for f in DELTA_FEATURES:
                cur = feats.get(f, math.nan)
                feats[f"delta:{f}"] = (cur - prev[f]) if prev is not None and not math.isnan(cur) and not math.isnan(prev.get(f, math.nan)) else math.nan
            recent = [h["error_rate"] for h in hist[-2:]] + [feats["error_rate"]]
            recent = [x for x in recent if not math.isnan(x)]
            feats["rollmean3:error_rate"] = float(np.mean(recent)) if recent else math.nan
            hist.append(feats)
            out.append(
                {
                    "service": service,
                    "epoch": r["_epoch"],
                    "window_start": r.get("window_start"),
                    "window_end": r.get("window_end"),
                    "in_reference_split": bool(r.get("in_reference_split")),
                    "features": feats,
                }
            )
    feature_names = BASE_FEATURES + dyn_keep + [f"delta:{f}" for f in DELTA_FEATURES] + ["rollmean3:error_rate"]
    return out, feature_names


def _label_rows(rows: List[Dict[str, Any]], events: Dict[str, List[float]], horizon_s: float, win_s: float) -> np.ndarray:
    """y=1 if an event for the same service starts after this window ends and within the horizon."""
    y = np.zeros(len(rows), dtype=int)
    for i, r in enumerate(rows):
        lo = r["epoch"] + win_s
        hi = lo + horizon_s
        for t in events.get(r["service"], []):
            if lo <= t < hi:
                y[i] = 1
                break
    return y


def _baselines(rows: List[Dict[str, Any]], feature_names: List[str]) -> Dict[str, Dict[str, Tuple[float, float]]]:
    """Per-service mean/std of each feature over Day 1's reference (baseline) period."""
    out: Dict[str, Dict[str, Tuple[float, float]]] = {}
    by_s: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_s[r["service"]].append(r)
    for s, items in by_s.items():
        ref = [r for r in items if r["in_reference_split"]] or items
        out[s] = {}
        for f in feature_names:
            vals = np.array([r["features"].get(f, math.nan) for r in ref], dtype=float)
            vals = vals[~np.isnan(vals)]
            if len(vals):
                out[s][f] = (float(vals.mean()), float(vals.std()))
    return out


def _drivers(row: Dict[str, Any], base: Dict[str, Tuple[float, float]], ranked_features: List[str], k: int = 3) -> List[Dict[str, Any]]:
    out = []
    for f in ranked_features:
        if f.startswith("service=") or f.startswith("delta:"):
            continue
        v = row["features"].get(f, math.nan)
        if math.isnan(v) or f not in base:
            continue
        mean, std = base[f]
        z = (v - mean) / (std if std > 1e-9 else max(abs(mean) * 0.1, 1e-6))
        if z > 1.0:
            out.append(
                {
                    "feature": f,
                    "label": _friendly(f),
                    "observed": round(v, 4),
                    "baseline": round(mean, 4),
                    "z_score": round(z, 2),
                }
            )
    out.sort(key=lambda d: -d["z_score"])
    return out[:k]


def _time_to_threshold(service_rows: List[Dict[str, Any]], base: Dict[str, Tuple[float, float]], win_s: float) -> Optional[Dict[str, Any]]:
    """Rough 'time to failure': extrapolate the recent error-rate trend to a 3-sigma danger line."""
    pts = [(r["epoch"], r["features"].get("error_rate", math.nan)) for r in service_rows[-6:]]
    pts = [(t, v) for t, v in pts if not math.isnan(v)]
    if len(pts) < 3:
        return None
    mean, std = base.get("error_rate", (0.0, 0.0))
    threshold = max(mean + 3 * std, 0.05)
    ts = np.array([p[0] for p in pts]) - pts[0][0]
    vs = np.array([p[1] for p in pts])
    if np.ptp(ts) == 0:
        return None
    slope = float(np.polyfit(ts, vs, 1)[0])  # error-rate units per second
    current = float(vs[-1])
    if current >= threshold:
        return {"metric": "error_rate", "threshold": round(threshold, 4), "current": round(current, 4), "status": "above_threshold", "eta_seconds": 0}
    if slope <= 0:
        return None
    eta = (threshold - current) / slope
    return {
        "metric": "error_rate",
        "threshold": round(threshold, 4),
        "current": round(current, 4),
        "slope_per_window": round(slope * win_s, 5),
        "status": "rising",
        "eta_seconds": round(eta, 1),
        "note": "Linear extrapolation of the last few windows; a rough indicator, not a guarantee.",
    }


def _make_model(y_train: np.ndarray):
    """XGBoost classifier tuned for small, imbalanced tables; RandomForest if xgboost is absent."""
    pos = max(int(y_train.sum()), 1)
    neg = max(int(len(y_train) - y_train.sum()), 1)
    if HAS_XGBOOST:
        return (
            XGBClassifier(
                n_estimators=300,
                max_depth=4,
                learning_rate=0.05,
                subsample=0.8,
                colsample_bytree=0.8,
                min_child_weight=1,
                scale_pos_weight=neg / pos,
                eval_metric="logloss",
                random_state=42,
                n_jobs=1,
            ),
            "xgboost",
        )
    return (
        RandomForestClassifier(
            n_estimators=200, min_samples_leaf=2, class_weight="balanced_subsample", random_state=42, n_jobs=1
        ),
        "random_forest",
    )


FORECAST_METRICS = [
    "error_rate",
    "warning_rate",
    "http_5xx_rate",
    "latency_p95_ms",
    "timeout_count",
    "unseen_event_count",
    "log_rate_per_sec",
    "operation_duration_p95_ms",
]
# Minimum "danger line" per metric, used when the baseline is flat (std = 0).
THRESHOLD_FLOORS = {
    "error_rate": 0.05,
    "warning_rate": 0.2,
    "http_5xx_rate": 0.02,
    "timeout_count": 1.0,
    "unseen_event_count": 1.0,
}
RISK_WEIGHTS = {
    "persistence": 0.25,
    "forecast_proximity": 0.25,
    "error_trend": 0.15,
    "latency_degradation": 0.10,
    "timeouts": 0.10,
    "co_occurring_services": 0.10,
    "supervised_model": 0.15,
}


def _risk_level(score: float) -> str:
    return "high" if score >= 60 else "medium" if score >= 30 else "low"


def _threshold(metric: str, base: Tuple[float, float]) -> float:
    mean, std = base
    t = mean + 3 * std
    if metric in THRESHOLD_FLOORS:
        t = max(t, THRESHOLD_FLOORS[metric])
    elif std <= 1e-9:
        t = max(t, abs(mean) * 2 if mean else 1.0)
    if metric.startswith("latency") or metric.startswith("operation"):
        t = max(t, 1.5 * mean)
    return t


def _forecast_service(
    service: str, srows: List[Dict[str, Any]], base: Dict[str, Tuple[float, float]], metrics: List[str],
    win_s: int, horizons_min: List[int], cutoff_epoch: float,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    out, skipped = [], []
    steps_for = {h: max(1, math.ceil(h * 60 / win_s)) for h in horizons_min}
    max_steps = max(steps_for.values())
    for m in metrics:
        pts = [(r["epoch"], r["features"].get(m, math.nan)) for r in srows]
        pts = [(t, v) for t, v in pts if not math.isnan(v)]
        if m not in base or len(pts) < MIN_POINTS:
            if pts:
                skipped.append(m)
            continue
        values = [v for _, v in pts]
        if max(values) == min(values) and values[-1] == 0:
            continue  # flat zero series: nothing to forecast
        model, table, fc, rmse = select_and_forecast(values, max_steps)
        if model is None:
            skipped.append(m)
            continue
        thr = _threshold(m, base[m])
        current = values[-1]
        lo_floor = 0.0 if min(values) >= 0 else -math.inf  # rates/counts/latencies cannot go negative
        horizon_results = []
        first_breach = None
        for h, k in sorted(steps_for.items()):
            f = fc[k - 1]
            band = 1.96 * rmse * math.sqrt(k)
            if current > thr:
                status = "already_above_threshold"
            elif f - band >= thr:
                status = "breach_likely"
            elif f >= thr:
                status = "breach_possible"
            else:
                status = "below_threshold"
            if status in ("breach_likely", "breach_possible") and first_breach is None:
                first_breach = h
            horizon_results.append({"horizon_minutes": h, "forecast": round(f, 6), "lower": round(max(lo_floor, f - band), 6), "upper": round(f + band, 6), "status": status})
        last_epoch = pts[-1][0]
        out.append(
            {
                "service": service,
                "metric": m,
                "metric_label": _friendly(m),
                "model_used": model,
                "backtest": table,
                "threshold": round(thr, 6),
                "threshold_basis": "baseline mean + 3 std (with an operational floor)",
                "baseline_mean": round(base[m][0], 6),
                "current": round(current, 6),
                "horizons": horizon_results,
                "first_breach_minutes": first_breach,
                "inputs_end": from_epoch(last_epoch + win_s),
                "observed": [{"time": from_epoch(t), "value": round(v, 6)} for t, v in pts[-40:]],
                "forecast": [
                    {"time": from_epoch(last_epoch + (k + 1) * win_s), "value": round(fc[k], 6), "lower": round(max(lo_floor, fc[k] - 1.96 * rmse * math.sqrt(k + 1)), 6), "upper": round(fc[k] + 1.96 * rmse * math.sqrt(k + 1), 6)}
                    for k in range(max_steps)
                ],
            }
        )
        assert last_epoch + win_s <= cutoff_epoch + 1e-6, "forecast input after prediction cutoff"
    return out, skipped


def _supervised(
    rows: List[Dict[str, Any]], feature_names: List[str], run: Day1Run, win_s: int, horizon_s: float,
    anomaly_events: Dict[str, List[float]],
) -> Tuple[Dict[str, Any], Optional[np.ndarray]]:
    gt = run.read_ground_truth()
    if gt["available"]:
        events: Dict[str, List[float]] = defaultdict(list)
        for g in gt["rows"]:
            if g["label"] == 1 and g["epoch"] is not None:
                events[g["service"]].append(g["epoch"])
        label_source = "dataset_failure_labels"
        independent = True
    else:
        events, label_source, independent = anomaly_events, "day1_verified_anomalies", False
    y = _label_rows(rows, events, horizon_s, win_s)
    n = len(rows)
    cut = int(n * 0.7)
    y_tr, y_te = y[:cut], y[cut:]
    info: Dict[str, Any] = {
        "target": f"Will a new {'labelled failure' if independent else 'Day 1 anomaly'} occur for this service within the next {int(horizon_s // 60) or horizon_s}{' min' if horizon_s >= 60 else ' s'}?",
        "label_source": label_source,
        "labels_independent_of_detectors": independent,
        "windows": n,
        "positive_windows": int(y.sum()),
        "split": "chronological 70% train / 30% test",
        "train_period": [rows[0]["window_start"], rows[cut - 1]["window_start"]] if cut > 0 else None,
        "test_period": [rows[cut]["window_start"], rows[-1]["window_start"]] if cut < n else None,
    }
    if n < 40 or int(y_tr.sum()) < 5 or int((1 - y_tr).sum()) < 5 or int(y_te.sum()) < 1:
        info.update(
            {
                "status": "skipped",
                "reason": f"Not enough labelled history: {int(y_tr.sum())} positive training windows and {int(y_te.sum())} positive test windows out of {n} (need >=5 and >=1).",
                "used_for_risk": False,
            }
        )
        return info, None

    X = np.array([[r["features"].get(f, math.nan) for f in feature_names] for r in rows], dtype=float)
    if not HAS_XGBOOST:
        med = np.nanmedian(X[:cut], axis=0)
        med = np.where(np.isnan(med), 0.0, med)
        X = np.where(np.isnan(X), med, X)
    model, method = _make_model(y_tr)
    model.fit(X[:cut], y_tr)
    p_te = model.predict_proba(X[cut:])[:, 1]

    # Persistence baseline: "a failure will follow if this window itself contained one".
    current = np.zeros(n)
    for i, r in enumerate(rows):
        current[i] = 1.0 if any(r["epoch"] <= t < r["epoch"] + win_s for t in events.get(r["service"], [])) else 0.0
    b_te = current[cut:]

    def _metrics(y_true: np.ndarray, score: np.ndarray) -> Dict[str, Any]:
        pred = (score >= 0.5).astype(int)
        out = {
            "precision": round(float(precision_score(y_true, pred, zero_division=0)), 3),
            "recall": round(float(recall_score(y_true, pred, zero_division=0)), 3),
            "f1": round(float(f1_score(y_true, pred, zero_division=0)), 3),
        }
        if 0 < y_true.sum() < len(y_true):
            out["roc_auc"] = round(float(roc_auc_score(y_true, score)), 3)
        return out

    m_model, m_base = _metrics(y_te, p_te), _metrics(y_te, b_te)
    beats = (m_model.get("roc_auc", 0) > m_base.get("roc_auc", 0.5) + 0.02) and m_model["f1"] >= m_base["f1"]
    final, _ = _make_model(y)
    final.fit(X, y)
    order = np.argsort(-final.feature_importances_)
    info.update(
        {
            "status": "trained",
            "model": method,
            "test_metrics": m_model,
            "baseline": {"name": "persistence (current window has a failure)", "test_metrics": m_base},
            "beats_baseline": bool(beats),
            "used_for_risk": bool(beats),
            "probabilities_calibrated": False,
            "feature_importance": [
                {"feature": feature_names[i], "label": _friendly(feature_names[i]), "importance": round(float(final.feature_importances_[i]), 4)}
                for i in order[:10]
                if final.feature_importances_[i] > 0
            ],
            "note": (
                "Model beats the persistence baseline on held-out data, so its score is one risk signal (uncalibrated)."
                if beats
                else "Model did not beat the persistence baseline on held-out data, so it is NOT used for risk."
            )
            + ("" if independent else " Labels come from Day 1 detections, not independent failure labels."),
        }
    )
    return info, final.predict_proba(X)[:, 1] if beats else None


def run_prediction_agent(run: Day1Run, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    config = dict(config or {})
    sizes = sorted({int(r.get("window_seconds") or 0) for r in run.window_rows if r.get("window_seconds")})
    limitations: List[str] = []
    if not sizes:
        return {"agent": "prediction", "status": "abstained", "predictions": [], "service_risk": [], "forecasts": [],
                "abstentions": [{"scope": "all", "reason": "Day 1 produced no window features."}], "limitations": ["No window features."]}
    win_s = int(config.get("window_seconds") or sizes[0])
    horizons_min = [int(h) for h in (config.get("horizons_minutes") or [1, 5, 10, 15])]
    horizon_windows = int(config.get("horizon_windows") or max(1, math.ceil(5 * 60 / win_s)))
    horizon_s = float(horizon_windows * win_s)

    rows, feature_names = _build_rows(run, win_s)
    if not rows:
        return {"agent": "prediction", "status": "abstained", "predictions": [], "service_risk": [], "forecasts": [],
                "abstentions": [{"scope": "all", "reason": f"No {win_s}s windows."}], "limitations": []}
    services = sorted({r["service"] for r in rows})
    for s in services:
        feature_names.append(f"service={s}")
    for r in rows:
        for s in services:
            r["features"][f"service={s}"] = 1.0 if r["service"] == s else 0.0
    feature_names = [f for f in feature_names if any(not math.isnan(r["features"].get(f, math.nan)) for r in rows)]
    missing = [_friendly(f) for f in BASE_FEATURES if f not in feature_names]
    if missing:
        limitations.append("Not measured in these logs (not used, not inferred): " + ", ".join(missing) + ".")
    rows.sort(key=lambda r: r["epoch"])
    cutoff_epoch = rows[-1]["epoch"] + win_s
    base = _baselines(rows, feature_names)

    anomaly_events: Dict[str, List[float]] = defaultdict(list)
    anomaly_ids_by_service: Dict[str, List[Tuple[float, str, List[str]]]] = defaultdict(list)
    for a in run.verified_anomalies or run.all_anomalies:
        t = to_epoch(a.get("window_start"))
        if t is None or t > cutoff_epoch:
            continue
        anomaly_events[str(a.get("affected_service"))].append(t)
        anomaly_ids_by_service[str(a.get("affected_service"))].append((t, a["anomaly_id"], list(a.get("supporting_log_ids") or [])[:3]))

    by_service: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_service[r["service"]].append(r)
    dyn_metrics = [f for f in feature_names if f.startswith("dyn:")]

    # A. forecasting
    forecasts: List[Dict[str, Any]] = []
    abstentions: List[Dict[str, Any]] = []
    for s, srows in by_service.items():
        fc, skipped = _forecast_service(s, srows, base.get(s, {}), FORECAST_METRICS + dyn_metrics, win_s, horizons_min, cutoff_epoch)
        forecasts.extend(fc)
        if len(srows) < MIN_POINTS:
            abstentions.append({"scope": s, "reason": f"Only {len(srows)} time windows of history (need {MIN_POINTS}) — no forecast."})
        elif skipped:
            abstentions.append({"scope": s, "reason": f"Too few observations to forecast: {', '.join(_friendly(m) for m in skipped)}."})

    # B. supervised
    supervised, sup_probs = _supervised(rows, feature_names, run, win_s, horizon_s, anomaly_events)
    if supervised["status"] == "skipped":
        limitations.append("Supervised prediction skipped: " + supervised["reason"])

    # C. heuristic risk + typed predictions
    idx_by_service: Dict[str, List[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        idx_by_service[r["service"]].append(i)
    recent_anomaly_services = {s for s, evs in anomaly_events.items() if any(t >= cutoff_epoch - 5 * win_s for t in evs)}
    ranked = [d["feature"] for d in supervised.get("feature_importance") or []] or [f for f in FORECAST_METRICS if f in feature_names]

    service_risk: List[Dict[str, Any]] = []
    predictions: List[Dict[str, Any]] = []
    for s, idxs in idx_by_service.items():
        srows = [rows[i] for i in idxs]
        last5 = srows[-5:]
        sb = base.get(s, {})
        signals: Dict[str, Optional[float]] = {}
        evs = anomaly_events.get(s, [])
        signals["persistence"] = sum(1 for r in last5 if any(r["epoch"] <= t < r["epoch"] + win_s for t in evs)) / max(len(last5), 1)
        er = [r["features"].get("error_rate", math.nan) for r in srows[-6:]]
        er = [v for v in er if not math.isnan(v)]
        if len(er) >= 3 and "error_rate" in sb:
            slope = float(np.polyfit(np.arange(len(er)), er, 1)[0])
            signals["error_trend"] = float(np.clip(slope * len(er) / max(sb["error_rate"][1], 0.01) / 3, 0, 1))
        else:
            signals["error_trend"] = None
        sfc = [f for f in forecasts if f["service"] == s]
        if sfc:
            prox = []
            for f in sfc:
                h5 = next((h for h in f["horizons"] if h["horizon_minutes"] >= 5), f["horizons"][-1])
                prox.append(np.clip((h5["forecast"] / f["threshold"] - 0.5) / 0.5, 0, 1) if f["threshold"] > 0 else 0)
            signals["forecast_proximity"] = float(max(prox))
        else:
            signals["forecast_proximity"] = None
        lat = srows[-1]["features"].get("latency_p95_ms", math.nan)
        signals["latency_degradation"] = (
            float(np.clip(lat / sb["latency_p95_ms"][0] - 1, 0, 1)) if not math.isnan(lat) and "latency_p95_ms" in sb and sb["latency_p95_ms"][0] > 0 else None
        )
        to = srows[-1]["features"].get("timeout_count", math.nan)
        signals["timeouts"] = (
            float(np.clip((to - sb["timeout_count"][0]) / max(3 * sb["timeout_count"][1], 1.0), 0, 1)) if not math.isnan(to) and "timeout_count" in sb else None
        )
        others = len(recent_anomaly_services - {s})
        signals["co_occurring_services"] = min(others / 2.0, 1.0) if s in recent_anomaly_services else 0.0
        signals["supervised_model"] = float(max(sup_probs[i] for i in idxs[-3:])) if sup_probs is not None else None

        avail = {k: v for k, v in signals.items() if v is not None}
        wsum = sum(RISK_WEIGHTS[k] for k in avail)
        score = round(100 * sum(RISK_WEIGHTS[k] * v for k, v in avail.items()) / wsum, 1) if wsum else 0.0
        level = _risk_level(score)
        drivers = _drivers(srows[-1], sb, ranked)
        breaches = sorted([f for f in sfc if f["first_breach_minutes"] is not None], key=lambda f: f["first_breach_minutes"])
        already = [
            f for f in sfc
            if f["metric"] in ("error_rate", "http_5xx_rate", "latency_p95_ms", "timeout_count")
            and f["horizons"] and f["horizons"][0]["status"] == "already_above_threshold"
        ]
        recent_anoms = sorted([a for a in anomaly_ids_by_service.get(s, []) if a[0] >= cutoff_epoch - 2 * win_s])

        if recent_anoms:
            ptype, issue = "ongoing_incident", "Anomaly is already occurring at the cutoff (current state, not a prediction)"
        elif breaches:
            b = breaches[0]
            ptype, issue = "forecast_threshold_breach", f"{b['metric_label']} forecast to cross {b['threshold']} within {b['first_breach_minutes']} min"
        elif already:
            ptype, issue = "ongoing_incident", f"{already[0]['metric_label']} is already above its danger line"
        elif sup_probs is not None and (signals["supervised_model"] or 0) >= 0.5 and level != "low":
            ptype, issue = "predicted_incident", "Supervised model expects a new failure within the horizon"
        elif level != "low":
            ptype, issue = "emerging_risk", "Signals are rising relative to the baseline"
        else:
            ptype, issue = None, None

        why_parts = [f"{d['label']} {d['observed']} vs baseline {d['baseline']}" for d in drivers]
        risk_entry = {
            "service": s,
            "risk_level": level,
            "risk_score": score,
            "score_type": "heuristic_risk (0-100, not a probability)",
            "signals": {k: (round(v, 3) if v is not None else None) for k, v in signals.items()},
            "signal_weights_used": {k: RISK_WEIGHTS[k] for k in avail},
            "drivers": drivers,
            "why": "; ".join(why_parts) if why_parts else ("Recent anomalies in this service" if signals["persistence"] else "Metrics close to baseline"),
            "prediction_type": ptype,
            "as_of": from_epoch(cutoff_epoch),
            "history_windows": len(srows),
        }
        service_risk.append(risk_entry)
        if ptype:
            b = breaches[0] if ptype == "forecast_threshold_breach" else None
            predictions.append(
                {
                    "prediction_id": f"PRED-{len(predictions) + 1:03d}",
                    "prediction_timestamp": from_epoch(cutoff_epoch),
                    "affected_service": s,
                    "prediction_type": ptype,
                    "predicted_issue": issue,
                    "forecast_horizon_minutes": b["first_breach_minutes"] if b else (int(horizon_s // 60) if ptype in ("emerging_risk", "predicted_incident") else 0),
                    "risk_level": level,
                    "risk_score": score,
                    "score_type": "heuristic_risk",
                    "forecast_metrics": [
                        {k: f[k] for k in ("metric", "model_used", "threshold", "current", "first_breach_minutes")} for f in (breaches or sfc)[:3]
                    ],
                    "precursor_signals": drivers,
                    "supporting_anomaly_ids": [a[1] for a in recent_anoms][:5],
                    "supporting_log_ids": [lid for a in recent_anoms for lid in a[2]][:6],
                    "model_used": b["model_used"] if b else ("supervised:" + supervised.get("model", "") if ptype == "predicted_incident" else "heuristic_risk"),
                    "confidence_rationale": (
                        f"Risk {score}/100 from {len(avail)} signal(s): "
                        + ", ".join(f"{k}={round(v, 2)}" for k, v in avail.items() if v)
                        + ". Heuristic score, not a calibrated probability."
                    ),
                    "limitations": [a["reason"] for a in abstentions if a["scope"] == s],
                    "validation_status": "pending",
                }
            )
    service_risk.sort(key=lambda d: -d["risk_score"])
    order = {"ongoing_incident": 0, "forecast_threshold_breach": 1, "predicted_incident": 2, "emerging_risk": 3}
    predictions.sort(key=lambda p: (order.get(p["prediction_type"], 9), -p["risk_score"]))

    model_counts: Dict[str, int] = defaultdict(int)
    for f in forecasts:
        model_counts[f["model_used"]] += 1
    return {
        "agent": "prediction",
        "status": "completed" if (predictions or forecasts or supervised["status"] == "trained") else "abstained",
        "prediction_cutoff": from_epoch(cutoff_epoch),
        "window_seconds": win_s,
        "horizons_minutes": horizons_min,
        "method": "forecasting + heuristic risk" + (" + supervised" if supervised.get("used_for_risk") else ""),
        "predictions": predictions,
        "service_risk": service_risk,
        "forecasts": forecasts,
        "forecast_model_selection": dict(model_counts),
        "supervised": supervised,
        "abstentions": abstentions,
        "limitations": limitations
        + ["Risk scores are heuristic (0-100) and are not calibrated failure probabilities."],
    }
