"""Prediction Agent allowlisted tools with real-time execution tracing."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.services.observability.tracer import AgentTracer
from app.services.prediction.forecasting import (
    backtest_forecaster,
    compute_temporal_features,
    detect_precursor_patterns,
    evaluate_supervised_feasibility,
    forecast_and_select_model,
    load_causal_window_rows,
)
from app.services.prediction.risk import compute_service_risk_assessment


class PredictionToolkit:
    def __init__(
        self,
        tracer: AgentTracer,
        trace_id: Optional[str],
        cutoff_timestamp: Optional[str] = None,
    ):
        self.tracer = tracer
        self.trace_id = trace_id
        self.cutoff_timestamp = cutoff_timestamp
        self.agent_name = "prediction"

    def get_window_features(
        self, features_parquet_path: Path, window_seconds: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "get_window_features",
            {"window_seconds": window_seconds, "cutoff": self.cutoff_timestamp},
        ) as box:
            rows = load_causal_window_rows(
                features_parquet_path,
                window_seconds=window_seconds,
                cutoff_timestamp=self.cutoff_timestamp,
            )
            box["output"] = {"rows_loaded": len(rows)}
            return rows

    def inspect_history_availability(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "inspect_history_availability", {"rows": len(rows)}
        ) as box:
            svcs: Dict[str, int] = {}
            for r in rows:
                svcs[r["service"]] = svcs.get(r["service"], 0) + 1
            sup = evaluate_supervised_feasibility(rows)
            res = {
                "services_window_counts": svcs,
                "sufficient_for_timeseries": any(c >= 4 for c in svcs.values()),
                "supervised_feasibility": sup,
            }
            box["output"] = {
                "services": len(svcs),
                "ts_sufficient": res["sufficient_for_timeseries"],
                "supervised_status": sup["supervised_status"],
            }
            return res

    def get_correlated_incidents(self, incidents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_correlated_incidents", {"count": len(incidents)}
        ) as box:
            box["output"] = {"incidents_seen": len(incidents)}
            return list(incidents)

    def identify_precursor_patterns(
        self, enriched_parquet_path: Path, service: str
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "identify_precursor_patterns", {"service": service}
        ) as box:
            sigs = detect_precursor_patterns(
                enriched_parquet_path, service, cutoff_timestamp=self.cutoff_timestamp
            )
            box["output"] = {"signals": len(sigs)}
            return sigs

    def calculate_metric_trends(self, service: str, service_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "calculate_metric_trends", {"service": service}
        ) as box:
            tf = compute_temporal_features(service_rows)
            box["output"] = {
                "window_count": tf["window_count"],
                "metrics_computed": len(tf["metrics"]),
                "consecutive_error_windows": tf["consecutive_error_windows"],
            }
            return tf

    def forecast_metric(
        self,
        service: str,
        metric_name: str,
        service_rows: List[Dict[str, Any]],
        window_seconds: int,
        horizons_minutes: List[int],
        baseline_stats: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "forecast_metric",
            {"service": service, "metric": metric_name, "horizons": horizons_minutes},
        ) as box:
            res = forecast_and_select_model(
                service=service,
                metric_name=metric_name,
                service_rows=service_rows,
                window_seconds=window_seconds,
                horizons_minutes=horizons_minutes,
                baseline_stats=baseline_stats,
            )
            box["output"] = {
                "model_selected": res["model_name"] if res else "abstained",
                "already_breaching": res["already_breaching"] if res else False,
                "breach_ts": res["predicted_breach_timestamp"] if res else None,
            }
            return res

    def backtest_forecast(self, vals: List[float], model_name: str) -> Optional[Dict[str, float]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "backtest_forecast", {"model": model_name, "n": len(vals)}
        ) as box:
            bt = backtest_forecaster(vals, model_name)
            box["output"] = bt or {"skipped": True}
            return bt

    def compare_forecasting_models(self, forecast_spec: Dict[str, Any]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "compare_forecasting_models",
            {"metric": forecast_spec["metric_name"]},
        ) as box:
            comp = forecast_spec.get("backtest_comparison") or {}
            box["output"] = {"selected": forecast_spec["model_name"], "models_compared": list(comp.keys())}
            return comp

    def estimate_threshold_crossing(self, forecast_spec: Dict[str, Any]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "estimate_threshold_crossing",
            {"service": forecast_spec["service"], "metric": forecast_spec["metric_name"]},
        ) as box:
            out = {
                "threshold": forecast_spec["threshold_value"],
                "already_breaching": forecast_spec["already_breaching"],
                "predicted_breach_timestamp": forecast_spec["predicted_breach_timestamp"],
            }
            box["output"] = out
            return out

    def calculate_risk_score(
        self,
        service: str,
        temporal_features: Dict[str, Any],
        forecasts: List[Dict[str, Any]],
        service_anomalies: List[Dict[str, Any]],
        correlated_incidents: List[Dict[str, Any]],
        precursor_signals: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "calculate_risk_score", {"service": service}
        ) as box:
            ra = compute_service_risk_assessment(
                service=service,
                temporal_features=temporal_features,
                forecasts=forecasts,
                service_anomalies=service_anomalies,
                correlated_incidents=correlated_incidents,
                precursor_signals=precursor_signals,
                cutoff_timestamp=self.cutoff_timestamp,
            )
            box["output"] = {
                "risk_score": ra["composite_risk_score"],
                "risk_level": ra["risk_level"],
                "abstained": ra["abstained"],
            }
            return ra

    def get_prediction_evidence(
        self,
        service_rows: List[Dict[str, Any]],
        precursor_signals: List[Dict[str, Any]],
        service_anomalies: List[Dict[str, Any]],
    ) -> List[str]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_prediction_evidence", {"anoms": len(service_anomalies)}
        ) as box:
            import json

            lids: List[str] = []
            for a in service_anomalies:
                for lid in a.get("supporting_log_ids") or []:
                    if lid not in lids:
                        lids.append(lid)
            for p in precursor_signals:
                for lid in p.get("supporting_log_ids") or []:
                    if lid not in lids:
                        lids.append(lid)
            for r in reversed(service_rows[-4:]):
                try:
                    for lid in json.loads(r.get("sample_log_ids_json") or "[]"):
                        if lid not in lids:
                            lids.append(str(lid))
                except Exception:
                    pass
            out = lids[:12]
            box["output"] = {"evidence_ids": len(out)}
            return out
