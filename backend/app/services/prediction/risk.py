"""Interpretable evidence-backed heuristic risk scoring & abstention logic."""
from typing import Any, Dict, List


def compute_service_risk_assessment(
    service: str,
    temporal_features: Dict[str, Any],
    forecasts: List[Dict[str, Any]],
    service_anomalies: List[Dict[str, Any]],
    correlated_incidents: List[Dict[str, Any]],
    precursor_signals: List[Dict[str, Any]],
    cutoff_timestamp: str | None = None,
) -> Dict[str, Any]:
    """Compute bounded 0-100 heuristic risk score without double-counting overlapping detectors.

    Note: Returned `composite_risk_score` is explicitly marked `score_type="heuristic_risk"`,
    never presented as a calibrated probability of failure.
    """
    win_cnt = int(temporal_features.get("window_count") or 0)
    metrics = temporal_features.get("metrics") or {}
    if win_cnt < 4 or not metrics:
        return {
            "service": service,
            "cutoff_timestamp": cutoff_timestamp,
            "score_type": "heuristic_risk",
            "composite_risk_score": 0.0,
            "risk_level": "abstained",
            "abstained": True,
            "abstain_reason": (
                f"Insufficient valid telemetry for {service} (windows={win_cnt}, numeric_metrics={len(metrics)}); "
                "prediction abstained cleanly."
            ),
            "component_scores": {},
            "limitations": [f"Minimum 4 chronological windows required for risk scoring (found {win_cnt})."],
        }

    # Normalize each distinct signal pillar into 0..100 before weighted combination
    consec = int(temporal_features.get("consecutive_error_windows") or 0)
    persistence_score = min(100.0, consec * 25.0)

    # Positive error/warning slope (max across rate metrics)
    err_info = metrics.get("error_rate") or {}
    warn_info = metrics.get("warning_rate") or {}
    http5_info = metrics.get("http_5xx_rate") or {}
    err_slope_raw = max(
        0.0,
        float(err_info.get("trend_slope") or 0.0) * 1000.0,
        float(http5_info.get("trend_slope") or 0.0) * 1000.0,
        float(warn_info.get("trend_slope") or 0.0) * 250.0,
    )
    error_trend_score = min(100.0, err_slope_raw * 2.0)

    # Forecast proximity: highest closeness to threshold across future forecast horizon points
    forecast_prox_score = 0.0
    already_breaching_metrics: List[str] = []
    future_breaching_metrics: List[str] = []
    for fc in forecasts:
        mname = fc["metric_name"]
        if fc.get("already_breaching"):
            already_breaching_metrics.append(mname)
            continue
        thr = float(fc.get("threshold_value") or 0.0)
        if thr <= 0:
            continue
        if fc.get("predicted_breach_timestamp"):
            future_breaching_metrics.append(mname)
            forecast_prox_score = max(forecast_prox_score, 90.0)
        else:
            max_fut = max((float(pt["value"]) for pt in fc.get("forecast_points") or []), default=0.0)
            ratio = min(1.0, max_fut / thr)
            forecast_prox_score = max(forecast_prox_score, round(ratio * 75.0, 2))

    # Latency / duration degradation
    lat_info = metrics.get("latency_p95_ms") or metrics.get("latency_mean_ms") or {}
    lat_slope = max(0.0, float(lat_info.get("trend_slope") or 0.0))
    lat_score = min(100.0, lat_slope * 1.2)

    # Precursor frequency (retries, timeouts, warning bursts, novel templates)
    precursor_count = sum(int(p.get("observed_count") or 0) for p in precursor_signals)
    timeout_delta = max(0.0, float(temporal_features.get("recent_timeout_delta") or 0.0))
    precursor_score = min(100.0, precursor_count * 4.0 + timeout_delta * 15.0)

    # Correlated multi-signal anomaly context (deduplicated max anomaly score + incident link, capped cleanly)
    svc_anom_scores = [float(a.get("anomaly_score") or 0.0) for a in service_anomalies]
    max_anom = max(svc_anom_scores, default=0.0)
    svc_incidents = [inc for inc in correlated_incidents if service in (inc.get("affected_services") or [])]
    corr_score = min(100.0, max_anom * 0.7 + (20.0 if svc_incidents else 0.0))

    weights = {
        "anomaly_persistence": 0.18,
        "error_frequency_trend": 0.22,
        "forecast_threshold_proximity": 0.25,
        "latency_degradation": 0.15,
        "correlated_abnormal_events": 0.12,
        "precursor_frequency": 0.08,
    }
    components = {
        "anomaly_persistence": round(persistence_score, 2),
        "error_frequency_trend": round(error_trend_score, 2),
        "forecast_threshold_proximity": round(forecast_prox_score, 2),
        "latency_degradation": round(lat_score, 2),
        "correlated_abnormal_events": round(corr_score, 2),
        "precursor_frequency": round(precursor_score, 2),
    }

    composite = round(sum(components[k] * weights[k] for k in weights), 2)

    # Distinguish ongoing breach clearly from clean future prediction
    if future_breaching_metrics:
        composite = max(composite, 72.0)
    elif already_breaching_metrics and composite < 55.0:
        composite = 55.0

    risk_level = "high" if composite >= 70.0 else ("medium" if composite >= 40.0 else "low")
    limitations: List[str] = [
        "Heuristic composite risk score (0-100); not a calibrated failure probability.",
    ]
    if not lat_info:
        limitations.append(f"Latency metrics absent in extracted {service} logs.")

    return {
        "service": service,
        "cutoff_timestamp": cutoff_timestamp,
        "score_type": "heuristic_risk",
        "composite_risk_score": composite,
        "risk_level": risk_level,
        "abstained": False,
        "abstain_reason": None,
        "already_breaching_metrics": already_breaching_metrics,
        "future_breaching_metrics": future_breaching_metrics,
        "component_scores": components,
        "limitations": limitations,
    }
