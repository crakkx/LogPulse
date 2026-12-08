"""Evidence and Insight Agent tools: log ID checks, DuckDB window queries, metric recalculation, and ranking."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.agents.contracts.schemas import CandidateAnomaly, Day2ValidationVerdict
from app.services.evidence.day2_validation import (
    verify_incident_deterministically,
    verify_prediction_deterministically,
    verify_recommendation_deterministically,
)
from app.services.evidence.service import (
    recalculate_metric_in_window,
    retrieve_window_evidence_duckdb,
    verify_candidate_deterministically,
    verify_log_ids_in_csv,
)
from app.services.observability.tracer import AgentTracer


class EvidenceVerificationToolkit:
    def __init__(self, tracer: AgentTracer, trace_id: Optional[str]):
        self.tracer = tracer
        self.trace_id = trace_id
        self.agent_name = "evidence_insight"

    def verify_log_ids(self, csv_path: Path, log_ids: List[str]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "verify_log_ids",
            {"log_id_count": len(log_ids)},
        ) as box:
            res = verify_log_ids_in_csv(csv_path, log_ids)
            box["output"] = {
                "verified_count": len(res["verified_ids"]),
                "missing_count": len(res["missing_ids"]),
            }
            return res

    def retrieve_window_evidence(
        self,
        enriched_parquet_path: Path,
        service: str,
        window_start: Optional[str],
        window_end: Optional[str],
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "retrieve_window_evidence",
            {"service": service, "window_start": window_start},
        ) as box:
            rows = retrieve_window_evidence_duckdb(
                enriched_parquet_path,
                service=service,
                window_start=window_start,
                window_end=window_end,
                limit=8,
            )
            box["output"] = {"rows_found": len(rows)}
            return rows

    def recalculate_metric(
        self,
        features_parquet_path: Path,
        service: str,
        metric_name: str,
        window_start: Optional[str],
        claimed_observed: Optional[float],
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "recalculate_metric",
            {"service": service, "metric": metric_name, "window_start": window_start},
        ) as box:
            res = recalculate_metric_in_window(
                features_parquet_path, service, metric_name, window_start, claimed_observed
            )
            box["output"] = res
            return res

    def check_anomaly_support(
        self,
        candidate: CandidateAnomaly,
        csv_path: Path,
        enriched_parquet_path: Path,
        features_parquet_path: Path,
        baselines_payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "check_anomaly_support",
            {"anomaly_id": candidate.anomaly_id, "service": candidate.affected_service},
        ) as box:
            res = verify_candidate_deterministically(
                candidate=candidate,
                csv_path=csv_path,
                enriched_parquet_path=enriched_parquet_path,
                features_parquet_path=features_parquet_path,
                baselines_payload=baselines_payload,
            )
            verdict = res["verdict"]
            box["output"] = {
                "validation_status": verdict.validation_status,
                "verified_claims": len(verdict.verified_claims),
                "unsupported_claims": len(verdict.unsupported_claims),
            }
            return res

    def rank_anomalies(self, anomalies: List[CandidateAnomaly]) -> List[CandidateAnomaly]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "rank_anomalies",
            {"count": len(anomalies)},
        ) as box:
            sev_order = {"critical": 4, "high": 3, "medium": 2, "low": 1}
            ranked = sorted(
                anomalies,
                key=lambda a: (
                    a.validation_status == "verified",
                    sev_order.get(a.severity, 0),
                    a.anomaly_score,
                ),
                reverse=True,
            )
            box["output"] = {"top_anomaly": ranked[0].anomaly_id if ranked else None}
            return ranked

    def check_correlation_support(
        self,
        incident: Dict[str, Any],
        csv_path: Path,
        verified_anomaly_ids: set[str],
        cutoff_timestamp: Optional[str] = None,
    ) -> Day2ValidationVerdict:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "check_correlation_support",
            {"incident_id": incident.get("incident_id")},
        ) as box:
            verdict = verify_incident_deterministically(
                incident=incident,
                csv_path=csv_path,
                verified_anomaly_ids=verified_anomaly_ids,
                cutoff_timestamp=cutoff_timestamp,
            )
            box["output"] = {
                "status": verdict.status,
                "errors": verdict.validation_errors,
            }
            return verdict

    def check_prediction_support(
        self,
        prediction: Dict[str, Any],
        csv_path: Path,
        risk_assessments: List[Dict[str, Any]],
        cutoff_timestamp: Optional[str] = None,
    ) -> Day2ValidationVerdict:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "check_prediction_support",
            {"prediction_id": prediction.get("prediction_id"), "service": prediction.get("affected_service")},
        ) as box:
            verdict = verify_prediction_deterministically(
                prediction=prediction,
                csv_path=csv_path,
                risk_assessments=risk_assessments,
                cutoff_timestamp=cutoff_timestamp,
            )
            box["output"] = {
                "status": verdict.status,
                "errors": verdict.validation_errors,
            }
            return verdict

    def check_recommendation_support(
        self,
        rec: Dict[str, Any],
        csv_path: Path,
        incident_ids: set[str],
        prediction_ids: set[str],
        anomaly_ids: set[str],
    ) -> Day2ValidationVerdict:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "check_recommendation_support",
            {"recommendation_id": rec.get("recommendation_id"), "action_type": rec.get("action_type")},
        ) as box:
            verdict = verify_recommendation_deterministically(
                rec=rec,
                csv_path=csv_path,
                incident_ids=incident_ids,
                prediction_ids=prediction_ids,
                anomaly_ids=anomaly_ids,
            )
            box["output"] = {
                "status": verdict.status,
                "errors": verdict.validation_errors,
            }
            return verdict
