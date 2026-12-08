"""Per-service Isolation Forest unsupervised multivariate detector with trusted local persistence."""
import json
import pickle
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pyarrow.parquet as pq
from sklearn.ensemble import IsolationForest

from app.core.config import get_settings
from app.core.security import safe_join

IFOREST_BASE_FEATURES = [
    "log_count",
    "error_rate",
    "warning_rate",
    "critical_count",
    "timeout_count",
    "unique_event_count",
    "http_request_count",
    "http_4xx_rate",
    "http_5xx_rate",
    "latency_mean_ms",
    "latency_p95_ms",
    "operation_duration_p95_ms",
]


def _extract_feature_matrix(
    rows: List[Dict[str, Any]],
    feature_names: List[str],
    impute_medians: Dict[str, float],
) -> np.ndarray:
    """Build numeric feature matrix using baseline-fitted median imputation (plus availability indicators)."""
    mat = np.zeros((len(rows), len(feature_names) * 2), dtype=np.float64)
    for i, r in enumerate(rows):
        for j, fname in enumerate(feature_names):
            val = r.get(fname)
            if val is not None and not (isinstance(val, float) and np.isnan(val)):
                mat[i, j] = float(val)
                mat[i, len(feature_names) + j] = 1.0  # present indicator
            else:
                mat[i, j] = impute_medians.get(fname, 0.0)
                mat[i, len(feature_names) + j] = 0.0  # missing indicator
    return mat


def train_and_score_isolation_forest(
    features_parquet_path: Path,
    baselines_payload: Dict[str, Any],
    models_dir: Path,
    window_seconds: int = 60,
    min_train_windows: int = 8,
    external_reference_parquet_path: Path | None = None,
) -> Dict[str, Any]:
    """Train separate deterministic IsolationForest models per service on reference windows and score eval windows."""
    settings = get_settings()
    seed = settings.isolation_forest_seed
    eval_all = pq.read_table(features_parquet_path).to_pylist()
    eval_win = [r for r in eval_all if int(r["window_seconds"]) == window_seconds]
    if not eval_win and eval_all:
        window_seconds = int(eval_all[0]["window_seconds"])
        eval_win = [r for r in eval_all if int(r["window_seconds"]) == window_seconds]

    if external_reference_parquet_path and external_reference_parquet_path.exists():
        ref_all = pq.read_table(external_reference_parquet_path).to_pylist()
        ref_win = [r for r in ref_all if int(r["window_seconds"]) == window_seconds]
        eval_target = eval_win
    else:
        ref_win = [r for r in eval_win if r.get("in_reference_split")]
        eval_target = [r for r in eval_win if not r.get("in_reference_split")]

    models_dir.mkdir(parents=True, exist_ok=True)
    trained_models: List[Dict[str, Any]] = []
    skipped_services: List[Dict[str, str]] = []
    iforest_findings: List[Dict[str, Any]] = []
    scored_windows: List[Dict[str, Any]] = []

    services = sorted({str(r["service"]) for r in eval_win})
    baselines = baselines_payload.get("baselines", {})

    for svc in services:
        svc_ref = [r for r in ref_win if str(r["service"]) == svc]
        svc_eval = [r for r in eval_target if str(r["service"]) == svc]
        if len(svc_ref) < min_train_windows or not svc_eval:
            skipped_services.append(
                {
                    "service": svc,
                    "reason": (
                        f"Insufficient reference windows ({len(svc_ref)} < {min_train_windows}) "
                        f"or evaluation windows ({len(svc_eval)}) for Isolation Forest"
                    ),
                }
            )
            continue

        # Select only features with >= 20% presence in reference windows (never train on all-missing features)
        b_stats = baselines.get(f"{svc}::{window_seconds}", {}).get("feature_stats", {})
        usable_features = [
            f
            for f in IFOREST_BASE_FEATURES
            if f in b_stats and float(b_stats[f].get("availability_pct") or 0.0) >= 20.0
        ]
        if len(usable_features) < 2:
            skipped_services.append(
                {"service": svc, "reason": "Fewer than 2 usable numerical features with >=20% coverage"}
            )
            continue

        medians = {f: float(b_stats[f]["median"]) for f in usable_features}
        X_train = _extract_feature_matrix(svc_ref, usable_features, medians)
        X_eval = _extract_feature_matrix(svc_eval, usable_features, medians)

        clf = IsolationForest(
            n_estimators=100,
            contamination="auto",
            random_state=seed,
        )
        clf.fit(X_train)

        ref_scores = clf.decision_function(X_train)
        # Calibrate alert threshold strictly against reference score 5th percentile (lower = more anomalous)
        threshold = float(np.percentile(ref_scores, 5))
        eval_scores = clf.decision_function(X_eval)

        safe_svc = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in svc)
        model_path = safe_join(models_dir, f"iforest_{safe_svc}_{window_seconds}s.pkl")
        with model_path.open("wb") as mf:
            pickle.dump(
                {
                    "model": clf,
                    "features": usable_features,
                    "medians": medians,
                    "threshold": threshold,
                    "seed": seed,
                },
                mf,
            )

        trained_models.append(
            {
                "service": svc,
                "dataset": svc_ref[0]["dataset"],
                "model_path": str(model_path),
                "feature_names": usable_features,
                "training_window_count": len(svc_ref),
                "random_seed": seed,
                "threshold": round(threshold, 6),
                "training_period": {
                    "start": svc_ref[0]["window_start"],
                    "end": svc_ref[-1]["window_end"],
                },
            }
        )

        for r, raw_score in zip(svc_eval, eval_scores):
            score_val = float(raw_score)
            # Convert decision_function to [0, 100] anomaly intensity relative to reference threshold
            norm_score = max(0.0, min(100.0, round((threshold - score_val) * 250.0 + 50.0, 2))) if score_val <= threshold else max(0.0, round(40.0 * max(0.0, 1.0 - score_val / max(1e-6, abs(threshold) + 0.15)), 2))
            is_anom = score_val < threshold
            scored_windows.append(
                {
                    "service": svc,
                    "window_start": r["window_start"],
                    "window_end": r["window_end"],
                    "decision_score": round(score_val, 5),
                    "threshold": round(threshold, 5),
                    "anomaly_score": norm_score,
                    "is_anomaly": is_anom,
                }
            )
            if is_anom:
                # Provide supporting feature deviations vs reference median (not causal attribution!)
                deviations: List[Dict[str, Any]] = []
                for fname in usable_features:
                    obs = r.get(fname)
                    if obs is None:
                        continue
                    med = medians[fname]
                    iqr = float(b_stats[fname].get("iqr") or 0.0)
                    std = float(b_stats[fname].get("std") or 0.0)
                    scale = max(iqr / 1.349, std, abs(med) * 0.1, 1e-4)
                    diff = (float(obs) - med) / scale
                    if abs(diff) >= 1.5:
                        deviations.append(
                            {
                                "feature": fname,
                                "observed": round(float(obs), 4),
                                "reference_median": round(med, 4),
                                "relative_shift": round(diff, 2),
                            }
                        )
                deviations.sort(key=lambda d: -abs(d["relative_shift"]))
                iforest_findings.append(
                    {
                        "detector": "isolation_forest",
                        "service": svc,
                        "window_start": r["window_start"],
                        "window_end": r["window_end"],
                        "decision_score": round(score_val, 5),
                        "threshold": round(threshold, 5),
                        "score": norm_score,
                        "severity": "high" if norm_score >= 75 else "medium",
                        "observation_count": int(r.get("log_count") or 0),
                        "feature_deviations": deviations[:4],
                        "supporting_log_ids": json.loads(r.get("sample_log_ids_json") or "[]")[:5],
                        "summary": (
                            f"Isolation Forest flagged multivariate window deviation in {svc} "
                            f"(decision_score={score_val:.4f} < threshold={threshold:.4f}; "
                            "supporting feature deviations vs reference medians only, not causal attribution)."
                        ),
                    }
                )

    return {
        "trained_models": trained_models,
        "skipped_services": skipped_services,
        "findings": sorted(iforest_findings, key=lambda x: -x["score"])[:20],
        "scored_windows": scored_windows,
        "window_seconds": window_seconds,
    }
