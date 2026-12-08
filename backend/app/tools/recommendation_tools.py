"""Recommendation Agent allowlisted tools with real-time execution tracing."""
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis import AnomalyFinding
from app.services.observability.tracer import AgentTracer
from app.services.recommendation.engine import (
    inspect_historical_similar_events,
    search_troubleshooting_kb,
)


class RecommendationToolkit:
    def __init__(
        self,
        db: Session,
        tracer: AgentTracer,
        trace_id: Optional[str],
        analysis_run_id: str,
        cutoff_timestamp: Optional[str] = None,
    ):
        self.db = db
        self.tracer = tracer
        self.trace_id = trace_id
        self.analysis_run_id = analysis_run_id
        self.cutoff_timestamp = cutoff_timestamp
        self.agent_name = "recommendation"

    def get_incident_details(self, incidents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_incident_details", {"count": len(incidents)}
        ) as box:
            box["output"] = {"incidents": len(incidents)}
            return list(incidents)

    def get_prediction_details(self, predictions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_prediction_details", {"count": len(predictions)}
        ) as box:
            box["output"] = {"predictions": len(predictions)}
            return list(predictions)

    def get_verified_evidence(self, state_verified: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_verified_evidence", {"run_id": self.analysis_run_id}
        ) as box:
            if state_verified:
                out = list(state_verified)
            else:
                rows = self.db.scalars(
                    select(AnomalyFinding).where(
                        AnomalyFinding.analysis_run_id == self.analysis_run_id,
                        AnomalyFinding.validation_status == "verified",
                    )
                ).all()
                out = [
                    {
                        "anomaly_id": r.anomaly_id,
                        "affected_service": r.affected_service,
                        "title": r.title,
                        "severity": r.severity,
                        "supporting_log_ids": r.supporting_log_ids,
                    }
                    for r in rows
                ]
            box["output"] = {"verified_anomalies": len(out)}
            return out

    def search_similar_historical_events(
        self, enriched_parquet_path: Path, service: str, query_terms: List[str]
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "search_similar_historical_events",
            {"service": service, "terms": query_terms[:4]},
        ) as box:
            res = inspect_historical_similar_events(
                enriched_parquet_path, service, query_terms, cutoff_timestamp=self.cutoff_timestamp
            )
            box["output"] = {
                "similar_count": res["similar_historical_count"],
                "outcome": res["outcome_classification"],
            }
            return res

    def inspect_historical_outcomes(self, hist_res: Dict[str, Any]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "inspect_historical_outcomes",
            {"outcome_type": hist_res.get("outcome_classification")},
        ) as box:
            box["output"] = {
                "observed_recovery": hist_res.get("observed_recovery", False),
                "remediation_known": False,
            }
            return {
                "outcome_classification": hist_res.get("outcome_classification", "unknown_remediation_action"),
                "remediation_action_known": False,
                "notes": hist_res.get("notes", []),
            }

    def search_troubleshooting_knowledge(self, query_text: str, top_k: int = 2) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "search_troubleshooting_knowledge",
            {"query": query_text[:90], "top_k": top_k},
        ) as box:
            hits = search_troubleshooting_kb(query_text, top_k=top_k)
            box["output"] = {"kb_matches": [h["kb_id"] for h in hits]}
            return hits

    def check_action_preconditions(self, kb_entry: Dict[str, Any], target_service: str) -> List[str]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "check_action_preconditions",
            {"kb_id": kb_entry.get("kb_id"), "service": target_service},
        ) as box:
            preconds = list(kb_entry.get("preconditions") or [])
            if not preconds:
                preconds = [f"Confirm live health status of {target_service} before intervening."]
            box["output"] = {"preconditions": len(preconds)}
            return preconds

    def assess_action_risk(self, action_text: str, action_type: str, kb_entry: Dict[str, Any]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "assess_action_risk",
            {"action_type": action_type},
        ) as box:
            disruptive_kw = ("restart", "drain", "scale", "delete", "purge", "rollback", "failover", "reload")
            is_disruptive = action_type == "mitigation" or any(
                k in action_text.lower() for k in disruptive_kw
            )
            requires_approval = bool(is_disruptive or kb_entry.get("requires_human_approval", False))
            risks = list(kb_entry.get("possible_risks") or [])
            if is_disruptive and not risks:
                risks.append("Disruptive operational change may drop active requests; human approval required.")
            box["output"] = {"requires_human_approval": requires_approval, "disruptive": is_disruptive}
            return {"requires_human_approval": requires_approval, "possible_risks": risks}
