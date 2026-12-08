"""Log Analysis Agent tools: Drain3 mining, LLM classification, embeddings, novelty & sequence analysis."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm.providers.base import BaseLLMProvider
from app.models.analysis import EventTemplateRecord
from app.services.event_intelligence.classification import EventClassificationService
from app.services.event_intelligence.embeddings import (
    compute_template_embeddings,
    search_similar_templates,
)
from app.services.event_intelligence.novelty import (
    analyze_intra_service_sequences,
    detect_event_frequency_spikes,
    detect_rare_events,
    detect_semantic_novelty,
    detect_unseen_events,
)
from app.services.event_intelligence.template_mining import (
    mine_templates_chronological,
    update_enriched_parquet_classifications,
)
from app.services.evidence.service import retrieve_window_evidence_duckdb
from app.services.observability.tracer import AgentTracer


class EventAnalysisToolkit:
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
        self.agent_name = "log_analysis"

    def inspect_dataset_profile(self, schema_profile: Dict[str, Any]) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "inspect_dataset_profile",
            {"total_records": schema_profile.get("total_records")},
        ) as box:
            summary = {
                "total_records": schema_profile.get("total_records", 0),
                "services": [s["service"] for s in schema_profile.get("services", [])],
                "timestamp_coverage_pct": schema_profile.get("timestamp_coverage_pct", 0.0),
            }
            box["output"] = summary
            return summary

    def get_event_history(self, dataset: str) -> Set[str]:
        with self.tracer.traced_tool(
            self.trace_id, self.agent_name, "get_event_history", {"dataset": dataset}
        ) as box:
            prev_rows = self.db.scalars(
                select(EventTemplateRecord.template_text).where(
                    EventTemplateRecord.dataset == dataset
                )
            ).all()
            hist = set(prev_rows)
            box["output"] = {"historical_templates_found": len(hist)}
            return hist

    def mine_event_templates(
        self,
        csv_path: Path,
        enriched_parquet_path: Path,
        templates_json_path: Path,
        known_reference_templates: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "mine_event_templates",
            {"csv_path": csv_path.name, "has_known_history": bool(known_reference_templates)},
        ) as box:
            res = mine_templates_chronological(
                csv_path=csv_path,
                enriched_parquet_path=enriched_parquet_path,
                templates_json_path=templates_json_path,
                known_reference_templates=known_reference_templates,
            )
            box["output"] = {
                "total_records": res["total_records"],
                "unique_templates": res["unique_templates"],
                "novel_templates": res["novel_templates"],
            }
            return res

    def classify_event_templates(
        self,
        dataset: str,
        templates: List[Dict[str, Any]],
        classifications_json_path: Path,
        enriched_parquet_path: Path,
        use_llm: bool = True,
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "classify_event_templates",
            {"template_count": len(templates), "use_llm": use_llm},
        ) as box:
            svc = EventClassificationService(self.db, provider=self.provider)
            cls_res = svc.classify_templates(
                dataset=dataset,
                templates=templates,
                output_json_path=classifications_json_path,
                use_llm=use_llm,
            )
            update_enriched_parquet_classifications(
                enriched_parquet_path, cls_res["by_event_id"]
            )
            box["output"] = {
                "classified_count": len(cls_res["by_event_id"]),
                "cache_hits": cls_res["cache_hits"],
                "llm_calls": cls_res["llm_calls"],
                "model_version": cls_res["model_version"],
            }
            return cls_res

    def compute_embeddings_and_novelty(
        self, templates: List[Dict[str, Any]], embeddings_npz_path: Path
    ) -> Dict[str, Any]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_semantic_novelty",
            {"template_count": len(templates)},
        ) as box:
            emb_res = compute_template_embeddings(templates, embeddings_npz_path)
            box["output"] = {
                "embedding_backend": emb_res["backend"],
                "embedded_templates": emb_res.get("count", 0),
            }
            return emb_res

    def search_similar_events(
        self, query_text: str, embeddings_npz_path: Path, top_k: int = 5
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "search_similar_events",
            {"query": query_text[:100], "top_k": top_k},
        ) as box:
            hits = search_similar_templates(query_text, embeddings_npz_path, top_k=top_k)
            box["output"] = {"matches": len(hits)}
            return hits

    def detect_rare_events(
        self,
        templates: List[Dict[str, Any]],
        classifications: Dict[str, Dict[str, Any]],
        total_records: int,
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_rare_events",
            {"template_count": len(templates)},
        ) as box:
            res = detect_rare_events(templates, classifications, total_records)
            box["output"] = {"rare_findings": len(res)}
            return res

    def detect_unseen_events(
        self,
        templates: List[Dict[str, Any]],
        classifications: Dict[str, Dict[str, Any]],
        novelty_scores: Dict[str, float],
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_unseen_events",
            {"template_count": len(templates)},
        ) as box:
            res = detect_unseen_events(templates, classifications, novelty_scores)
            box["output"] = {"unseen_findings": len(res)}
            return res

    def detect_event_frequency_spikes(
        self,
        enriched_records: List[Dict[str, Any]],
        classifications: Dict[str, Dict[str, Any]],
        window_seconds: int = 60,
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_event_frequency_spikes",
            {"records": len(enriched_records), "window_seconds": window_seconds},
        ) as box:
            res = detect_event_frequency_spikes(enriched_records, classifications, window_seconds)
            box["output"] = {"spike_findings": len(res)}
            return res

    def detect_semantic_novelty_findings(
        self,
        templates: List[Dict[str, Any]],
        classifications: Dict[str, Dict[str, Any]],
        novelty_scores: Dict[str, float],
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "detect_semantic_novelty_findings",
            {"templates": len(templates)},
        ) as box:
            res = detect_semantic_novelty(templates, classifications, novelty_scores)
            box["output"] = {"semantic_novelty_findings": len(res)}
            return res

    def analyze_event_sequences(
        self, enriched_records: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "analyze_event_sequences",
            {"records": len(enriched_records)},
        ) as box:
            res = analyze_intra_service_sequences(enriched_records)
            box["output"] = {"sequence_findings": len(res)}
            return res

    def retrieve_log_evidence(
        self,
        enriched_parquet_path: Path,
        service: Optional[str] = None,
        window_start: Optional[str] = None,
        window_end: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        with self.tracer.traced_tool(
            self.trace_id,
            self.agent_name,
            "retrieve_log_evidence",
            {"service": service, "window_start": window_start},
        ) as box:
            rows = retrieve_window_evidence_duckdb(
                enriched_parquet_path, service=service, window_start=window_start, window_end=window_end, limit=8
            )
            box["output"] = {"retrieved_rows": len(rows)}
            return rows
