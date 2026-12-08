"""Metric Intelligence Agent tools: schema inspection, feature engineering, baselines, statistical & Isolation Forest."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.agents.contracts.schemas import FeatureSelectionPlan
from app.llm.providers.base import BaseLLMProvider
from app.services.anomaly_detection.isolation_forest import train_and_score_isolation_forest
from app.services.anomaly_detection.statistical import run_statistical_and_trend_detectors
from app.services.baselines.service import build_baselines
from app.services.evidence.service import retrieve_window_evidence_duckdb
from app.services.feature_engineering.selection import (
    build_feature_selection_plan,
    profile_available_metrics,
)
from app.services.feature_engineering.windows import build_window_features
from app.services.observability.tracer import AgentTracer


class MetricIntelligenceToolkit:
    def __init__(
        self,
        db: Session,
        tracer: AgentTracer,
        trace_id: Optional[str],
        provider: Optional[BaseLLMProvider] = None,
    ):
        self.db = db
        self.tracer = tracer
        self.trace_id = trace_id
        self.provider = provider
        self.agent_name = "metric_intelligence"

    def inspect_schema(self, schema_profile: Dict[str, Any]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "inspect_schema", {}
        ) as box:
            info = {
                "canonical_metrics": list((schema_profile.get("canonical_metrics") or {}).keys()),
                "dynamic_metrics": list((schema_profile.get("dynamic_metrics") or {}).keys()),
                "excluded_fields": list((schema_profile.get("excluded_fields") or {}).keys()),
            }
            box["output"] = info
            return info

    def profile_metrics(self, csv_path: Path) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "profile_metrics", {"csv_path": csv_path.name}
        ) as box:
            prof = profile_available_metrics(csv_path, self.db)
            box["output"] = {
                "duration_seconds": prof["duration_seconds"],
                "services": [s["service"] for s in prof["services"]],
                "canonical_metrics": list(prof["canonical_metrics"].keys()),
                "dynamic_metrics": list(prof["dynamic_metrics"].keys()),
            }
            return prof

    def select_features(
        self,
        profile: Dict[str, Any],
        window_candidates: Optional[List[int]] = None,
        use_llm: bool = True,
    ) -> tuple[FeatureSelectionPlan, int]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "select_features",
            {"window_candidates": window_candidates},
        ) as box:
            plan, llm_calls = build_feature_selection_plan(
                profile,
                window_candidates=window_candidates,
                provider=self.provider,
                use_llm=use_llm,
            )
            box["output"] = {
                "selected_count": len(plan.selected_features),
                "windows": plan.window_seconds,
                "llm_calls": llm_calls,
            }
            return plan, llm_calls

    def generate_window_features(
        self,
        enriched_parquet_path: Path,
        features_parquet_path: Path,
        window_sizes: List[int],
        dynamic_metric_names: List[str],
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "generate_window_features",
            {"window_sizes": window_sizes, "dynamic_metrics": dynamic_metric_names},
        ) as box:
            res = build_window_features(
                enriched_parquet_path=enriched_parquet_path,
                features_parquet_path=features_parquet_path,
                window_sizes=window_sizes,
                dynamic_metric_names=dynamic_metric_names,
            )
            box["output"] = {
                "windows_created": res["windows_created"],
                "services": res["services"],
            }
            return res

    def build_baseline(
        self,
        features_parquet_path: Path,
        baselines_json_path: Path,
        dynamic_metric_names: List[str],
        external_reference_parquet_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "build_baseline",
            {"has_external_ref": bool(external_reference_parquet_path)},
        ) as box:
            res = build_baselines(
                features_parquet_path=features_parquet_path,
                baselines_json_path=baselines_json_path,
                dynamic_metric_names=dynamic_metric_names,
                external_reference_parquet_path=external_reference_parquet_path,
            )
            box["output"] = {
                "reference_type": res["reference_type"],
                "service_window_baselines": len(res["baselines"]),
            }
            return res

    def detect_statistical_anomalies(
        self,
        features_parquet_path: Path,
        enriched_parquet_path: Path,
        baselines_payload: Dict[str, Any],
        dynamic_metric_names: List[str],
        primary_window_seconds: int,
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_statistical_anomalies",
            {"window_seconds": primary_window_seconds},
        ) as box:
            res = run_statistical_and_trend_detectors(
                features_parquet_path=features_parquet_path,
                enriched_parquet_path=enriched_parquet_path,
                baselines_payload=baselines_payload,
                dynamic_metric_names=dynamic_metric_names,
                primary_window_seconds=primary_window_seconds,
            )
            box["output"] = {
                "statistical_findings": len(res["statistical_findings"]),
                "trend_findings": len(res["trend_findings"]),
                "critical_singles": len(res["critical_single_findings"]),
            }
            return res

    def train_and_run_isolation_forest(
        self,
        features_parquet_path: Path,
        baselines_payload: Dict[str, Any],
        models_dir: Path,
        window_seconds: int,
        external_reference_parquet_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "train_isolation_forest",
            {"window_seconds": window_seconds},
        ) as train_box:
            res = train_and_score_isolation_forest(
                features_parquet_path=features_parquet_path,
                baselines_payload=baselines_payload,
                models_dir=models_dir,
                window_seconds=window_seconds,
                external_reference_parquet_path=external_reference_parquet_path,
            )
            train_box["output"] = {
                "models_trained": len(res["trained_models"]),
                "skipped_services": len(res["skipped_services"]),
            }
        self.tracer.record_tool_call(
            self.trace_id,
            self.agent_name,
            "run_isolation_forest",
            {"window_seconds": res["window_seconds"]},
            {"scored_windows": len(res["scored_windows"]), "findings": len(res["findings"])},
            "success",
            5.0,
        )
        return res

    def retrieve_metric_evidence(
        self,
        enriched_parquet_path: Path,
        service: str,
        window_start: Optional[str],
        window_end: Optional[str],
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "retrieve_metric_evidence",
            {"service": service, "window_start": window_start},
        ) as box:
            rows = retrieve_window_evidence_duckdb(
                enriched_parquet_path,
                service=service,
                window_start=window_start,
                window_end=window_end,
                limit=8,
            )
            box["output"] = {"evidence_rows": len(rows)}
            return rows
