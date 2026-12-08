"""Correlation Agent allowlisted tools wrapped with real-time execution tracing."""
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import networkx as nx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis import AnomalyFinding
from app.services.correlation.engine import (
    _fetch_logs_by_ids,
    _time_delta_sec,
    build_candidate_relationships_and_graph,
    extract_service_context,
    get_nearby_log_events,
    group_incidents_from_graph,
    trace_request_id,
    trace_resource_id,
)
from app.services.event_intelligence.embeddings import search_similar_templates
from app.services.observability.tracer import AgentTracer


class CorrelationToolkit:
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
        self.agent_name = "correlation"

    def get_verified_anomalies(self, state_verified: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_verified_anomalies", {"run_id": self.analysis_run_id}
        ) as box:
            if state_verified is not None and len(state_verified) > 0:
                items = list(state_verified)
            else:
                rows = self.db.scalars(
                    select(AnomalyFinding)
                    .where(
                        AnomalyFinding.analysis_run_id == self.analysis_run_id,
                        AnomalyFinding.validation_status == "verified",
                    )
                    .order_by(AnomalyFinding.anomaly_score.desc())
                ).all()
                items = [
                    {
                        "anomaly_id": r.anomaly_id,
                        "dataset": r.dataset,
                        "run_id": r.run_id,
                        "title": r.title,
                        "anomaly_type": r.anomaly_type,
                        "affected_service": r.affected_service,
                        "affected_component": r.affected_component,
                        "window_start": r.window_start,
                        "window_end": r.window_end,
                        "severity": r.severity,
                        "anomaly_score": r.anomaly_score,
                        "detected_by": r.detected_by,
                        "metrics": r.metrics,
                        "supporting_log_ids": r.supporting_log_ids,
                        "evidence_summary": r.evidence_summary,
                    }
                    for r in rows
                ]
            box["output"] = {"verified_anomalies": len(items)}
            return items

    def retrieve_related_logs(
        self, enriched_parquet_path: Path, csv_path: Optional[Path], log_ids: List[str]
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "retrieve_related_logs", {"log_id_count": len(log_ids)}
        ) as box:
            rows = _fetch_logs_by_ids(
                enriched_parquet_path, csv_path, log_ids, cutoff_timestamp=self.cutoff_timestamp
            )
            box["output"] = {"retrieved_rows": len(rows)}
            return rows

    def trace_request(
        self, enriched_parquet_path: Path, request_id: str, csv_path: Optional[Path] = None
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "trace_request", {"request_id": request_id}
        ) as box:
            res = trace_request_id(
                enriched_parquet_path, request_id, csv_path=csv_path, cutoff_timestamp=self.cutoff_timestamp
            )
            box["output"] = {
                "total_count": res["total_count"],
                "high_fanout": res["is_high_fanout_context"],
            }
            return res

    def trace_resource(
        self, enriched_parquet_path: Path, resource_id: str, csv_path: Optional[Path] = None
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "trace_resource", {"resource_id": resource_id}
        ) as box:
            res = trace_resource_id(
                enriched_parquet_path, resource_id, csv_path=csv_path, cutoff_timestamp=self.cutoff_timestamp
            )
            box["output"] = {"total_count": res["total_count"]}
            return res

    def get_nearby_events(
        self,
        enriched_parquet_path: Path,
        anchor_timestamp: str,
        window_seconds: float = 30.0,
        service: Optional[str] = None,
        csv_path: Optional[Path] = None,
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "get_nearby_events",
            {"anchor": anchor_timestamp, "window_s": window_seconds, "service": service},
        ) as box:
            rows = get_nearby_log_events(
                enriched_parquet_path,
                anchor_timestamp=anchor_timestamp,
                window_seconds=window_seconds,
                service=service,
                csv_path=csv_path,
                cutoff_timestamp=self.cutoff_timestamp,
            )
            box["output"] = {"nearby_count": len(rows)}
            return rows

    def search_similar_events(
        self, query_text: str, embeddings_npz_path: Path, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "search_similar_events", {"query": query_text[:80], "top_k": top_k}
        ) as box:
            hits = search_similar_templates(query_text, embeddings_npz_path, top_k=top_k)
            box["output"] = {"hits": len(hits)}
            return hits

    def get_service_context(
        self, enriched_parquet_path: Path, csv_path: Optional[Path], service: str
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_service_context", {"service": service}
        ) as box:
            ctx = extract_service_context(
                enriched_parquet_path, csv_path, service, cutoff_timestamp=self.cutoff_timestamp
            )
            box["output"] = {
                "components": len(ctx.get("components", [])),
                "dependencies": len(ctx.get("observed_dependencies", [])),
            }
            return ctx

    def find_dependency_evidence(
        self, enriched_parquet_path: Path, csv_path: Optional[Path], services: List[str]
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "find_dependency_evidence", {"services": services[:6]}
        ) as box:
            deps: Dict[str, Any] = {}
            for s in services[:10]:
                ctx = extract_service_context(
                    enriched_parquet_path, csv_path, s, cutoff_timestamp=self.cutoff_timestamp
                )
                deps[s] = ctx.get("observed_dependencies", [])
            box["output"] = {"services_checked": len(deps)}
            return deps

    def build_event_graph(
        self,
        dataset: str,
        run_id: str,
        anomalies: List[Dict[str, Any]],
        enriched_parquet_path: Path,
        csv_path: Optional[Path] = None,
        embeddings_npz_path: Optional[Path] = None,
        max_proximity_seconds: float = 60.0,
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "build_event_graph",
            {"anomalies": len(anomalies), "max_proximity_seconds": max_proximity_seconds},
        ) as box:
            bundle = build_candidate_relationships_and_graph(
                dataset=dataset,
                run_id=run_id,
                anomalies=anomalies,
                enriched_parquet_path=enriched_parquet_path,
                csv_path=csv_path,
                embeddings_npz_path=embeddings_npz_path,
                cutoff_timestamp=self.cutoff_timestamp,
                max_proximity_seconds=max_proximity_seconds,
            )
            g: nx.MultiDiGraph = bundle["graph"]
            box["output"] = {
                "nodes": g.number_of_nodes(),
                "edges": g.number_of_edges(),
                "relationships": len(bundle["relationships"]),
            }
            return bundle

    def inspect_graph_neighbors(self, graph: nx.MultiDiGraph, node_id: str) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "inspect_graph_neighbors", {"node_id": node_id}
        ) as box:
            if node_id not in graph:
                box["output"] = {"found": False, "neighbors": 0}
                return {"found": False, "edges": []}
            edges_info = [
                {"source": u, "target": v, "relationship_type": d.get("relationship_type"), "score": d.get("relationship_score")}
                for u, v, d in list(graph.edges(node_id, data=True))[:20]
            ]
            box["output"] = {"found": True, "neighbors": len(edges_info)}
            return {"found": True, "edges": edges_info}

    def group_related_events(
        self,
        graph_bundle: Dict[str, Any],
        enriched_parquet_path: Path,
        csv_path: Optional[Path] = None,
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "group_related_events", {"dataset": graph_bundle["dataset"]}
        ) as box:
            incidents = group_incidents_from_graph(
                graph_bundle,
                enriched_parquet_path=enriched_parquet_path,
                csv_path=csv_path,
                cutoff_timestamp=self.cutoff_timestamp,
            )
            box["output"] = {"incident_groups": len(incidents)}
            return incidents

    def build_event_timeline(self, incident: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "build_event_timeline", {"incident_id": incident["incident_id"]}
        ) as box:
            tl = sorted(
                incident.get("event_timeline") or [],
                key=lambda e: (str(e.get("timestamp") or ""), int(e.get("sequence_index") or 0)),
            )
            for idx, e in enumerate(tl, 1):
                e["sequence_index"] = idx
            box["output"] = {"timeline_events": len(tl)}
            return tl

    def verify_relationship(
        self,
        relationship: Dict[str, Any],
        rows_by_id: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "verify_relationship",
            {"relationship_type": relationship.get("relationship_type")},
        ) as box:
            refs: List[str] = [str(r) for r in (relationship.get("evidence_refs") or []) if r in rows_by_id]
            ok = len(refs) > 0
            if relationship.get("relationship_type") == "same_request" and len(refs) >= 2:
                r0, r1 = rows_by_id[refs[0]], rows_by_id[refs[1]]
                ok = bool(r0.get("request_id") and r0.get("request_id") == r1.get("request_id"))
            if relationship.get("relationship_type") == "temporal_proximity" and relationship.get("evidence_status") == "observed":
                ok = False
            delta = None
            if len(refs) >= 2:
                delta = _time_delta_sec(rows_by_id[refs[0]].get("timestamp"), rows_by_id[refs[1]].get("timestamp"))
            box["output"] = {"supported": ok, "verified_refs": len(refs), "delta_s": delta}
            return {"supported": ok, "verified_refs": refs}
