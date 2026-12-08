"""Run-isolated, read-only tool suite for the Conversational Advisor Agent (all 18 allowlisted tools)."""
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.llm.sanitizer import redact_sensitive_line
from app.models.analysis import (
    AgentExecutionTrace,
    AnalysisRun,
    AnomalyFinding,
    BaselineVersionRecord,
    Day1Report,
)
from app.models.analysis_day2 import (
    FinalReportRecord,
    IncidentRecord,
    MetricForecastRecord,
    PredictionRecord,
    RecommendationRecord,
)
from app.services.correlation.engine import trace_request_id, trace_resource_id
from app.services.event_intelligence.embeddings import search_similar_templates
from app.services.evidence.service import verify_log_ids_in_csv
from app.services.observability.tracer import sanitize_args
from app.services.prediction.forecasting import load_causal_window_rows


class AdvisorToolkit:
    """Strictly read-only, dataset/run-isolated operational tools with timing & trace logging."""

    TOOL_NAMES = (
        "list_datasets",
        "get_dataset_profile",
        "get_analysis_summary",
        "get_anomalies",
        "get_incidents",
        "get_incident_timeline",
        "get_correlation_graph",
        "get_predictions",
        "get_forecast_metrics",
        "get_recommendations",
        "query_metric_history",
        "compare_with_baseline",
        "search_logs",
        "trace_request",
        "trace_resource",
        "search_similar_events",
        "get_evidence",
        "get_agent_execution_trace",
    )

    def __init__(self, db: Session, run: AnalysisRun):
        self.db = db
        self.run = run
        self.analysis_run_id = run.id
        self.cutoff_timestamp = run.cutoff_timestamp
        self.paths = dict(run.artifact_paths or {})
        self.call_log: List[Dict[str, Any]] = []

    def dispatch(self, tool_name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Execute an allowlisted tool cleanly by name with sanitized arguments & execution tracing."""
        if tool_name not in self.TOOL_NAMES:
            return {"error": f"Tool '{tool_name}' is not in the read-only allowlist."}
        clean_args = sanitize_args(args or {})
        t0 = time.perf_counter()
        status = "success"
        try:
            fn = getattr(self, tool_name)
            result = fn(**(args or {}))
            summary = {
                "keys": list(result.keys())[:10] if isinstance(result, dict) else [],
                "count": (
                    len(result)
                    if isinstance(result, list)
                    else len(result.get("items", []))
                    if isinstance(result, dict) and isinstance(result.get("items"), list)
                    else None
                ),
            }
            return result
        except TypeError as exc:
            status = "failed"
            summary = {"error": f"Invalid arguments: {exc}"[:200]}
            return summary
        except Exception as exc:
            status = "failed"
            summary = {"error": str(exc)[:200]}
            return summary
        finally:
            self.call_log.append(
                {
                    "tool_name": tool_name,
                    "sanitized_args": clean_args,
                    "output_summary": sanitize_args(summary),
                    "status": status,
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
            )

    def _enriched_path(self) -> Optional[Path]:
        p = self.paths.get("enriched_logs_parquet")
        return Path(p) if p and Path(p).exists() else None

    def _csv_path(self) -> Optional[Path]:
        p = self.paths.get("parsed_logs_csv")
        return Path(p) if p and Path(p).exists() else None

    def _features_path(self) -> Optional[Path]:
        p = self.paths.get("window_features_parquet")
        return Path(p) if p and Path(p).exists() else None

    def _embeddings_path(self) -> Optional[Path]:
        p = self.paths.get("embeddings_npz")
        return Path(p) if p and Path(p).exists() else None

    def list_datasets(self) -> Dict[str, Any]:
        runs = self.db.scalars(
            select(AnalysisRun).order_by(AnalysisRun.created_at.desc()).limit(25)
        ).all()
        return {
            "current_analysis_run_id": self.analysis_run_id,
            "current_dataset": self.run.dataset,
            "items": [
                {
                    "analysis_run_id": r.id,
                    "dataset": r.dataset,
                    "run_id": r.run_id,
                    "investigation_mode": r.investigation_mode,
                    "status": r.status,
                    "verified_anomalies": r.verified_anomalies,
                    "correlated_incidents": r.correlated_incidents,
                    "predicted_risks": r.predicted_risks,
                }
                for r in runs
            ],
        }

    def get_dataset_profile(self) -> Dict[str, Any]:
        prof = dict(self.run.schema_profile or {})
        dyn = prof.get("dynamic_metrics") or {}
        alloc_only = [k for k, v in dyn.items() if isinstance(v, dict) and v.get("is_allocation_accounting")]
        return {
            "dataset": self.run.dataset,
            "run_id": self.run.run_id,
            "total_records": prof.get("total_records", 0),
            "services": prof.get("services", []),
            "timestamp_coverage_pct": prof.get("timestamp_coverage_pct", 0.0),
            "canonical_metrics": list((prof.get("canonical_metrics") or {}).keys()),
            "dynamic_metrics": list(dyn.keys()),
            "allocation_accounting_fields": alloc_only,
            "unavailable_measurements_note": (
                "Fields like cpu_utilization_pct or host_memory_rss_mb are unavailable unless listed in canonical/dynamic metrics; "
                f"allocation accounting fields ({', '.join(alloc_only) or 'none'}) represent capacity allocation, NOT live utilization."
            ),
        }

    def get_analysis_summary(self) -> Dict[str, Any]:
        fr = self.db.scalar(
            select(FinalReportRecord).where(FinalReportRecord.analysis_run_id == self.analysis_run_id)
        )
        if fr and fr.summary_payload:
            p = dict(fr.summary_payload)
            return {
                "scope": p.get("scope"),
                "executive_summary": p.get("executive_summary"),
                "summary_counts": p.get("summary_counts", {}),
                "limitations": p.get("data_quality_limitations", [])[:8],
            }
        d1 = self.db.scalar(
            select(Day1Report).where(Day1Report.analysis_run_id == self.analysis_run_id)
        )
        if d1 and d1.summary_payload:
            p = dict(d1.summary_payload)
            return {
                "scope": p.get("scope"),
                "executive_summary": p.get("executive_summary"),
                "verified_anomalies": len(p.get("top_validated_anomalies") or []),
                "limitations": p.get("data_quality_limitations", [])[:8],
            }
        return {"message": "Summary report not generated yet for this analysis run."}

    def get_anomalies(
        self, service: Optional[str] = None, severity: Optional[str] = None, limit: int = 15
    ) -> Dict[str, Any]:
        stmt = select(AnomalyFinding).where(AnomalyFinding.analysis_run_id == self.analysis_run_id)
        if service:
            stmt = stmt.where(AnomalyFinding.affected_service == service)
        if severity:
            stmt = stmt.where(AnomalyFinding.severity == severity)
        rows = self.db.scalars(stmt.order_by(AnomalyFinding.anomaly_score.desc()).limit(min(limit, 50))).all()
        return {
            "items": [
                {
                    "anomaly_id": a.anomaly_id,
                    "title": a.title,
                    "service": a.affected_service,
                    "component": a.affected_component,
                    "severity": a.severity,
                    "anomaly_score": a.anomaly_score,
                    "validation_status": a.validation_status,
                    "window_start": a.window_start,
                    "supporting_log_ids": (a.supporting_log_ids or [])[:5],
                    "evidence_summary": a.evidence_summary[:240],
                }
                for a in rows
            ]
        }

    def get_incidents(
        self, service: Optional[str] = None, incident_id: Optional[str] = None
    ) -> Dict[str, Any]:
        stmt = select(IncidentRecord).where(IncidentRecord.analysis_run_id == self.analysis_run_id)
        if incident_id:
            stmt = stmt.where(IncidentRecord.incident_id == incident_id)
        rows = self.db.scalars(stmt.order_by(IncidentRecord.incident_id.asc())).all()
        items = []
        for inc in rows:
            if service and service not in (inc.affected_services or []):
                continue
            items.append(
                {
                    "incident_id": inc.incident_id,
                    "title": inc.title,
                    "incident_type": inc.incident_type,
                    "severity": inc.severity,
                    "confidence_score": inc.confidence_score,
                    "confidence_rationale": inc.confidence_rationale,
                    "affected_services": inc.affected_services,
                    "affected_components": inc.affected_components,
                    "related_anomaly_ids": [],
                    "start_timestamp": inc.start_timestamp,
                    "end_timestamp": inc.end_timestamp,
                    "possible_initiating_event": inc.possible_initiating_event,
                    "missing_context": inc.missing_context,
                    "evidence_refs": (inc.evidence_refs or [])[:8],
                    "validation_status": inc.validation_status,
                }
            )
        return {"items": items}

    def get_incident_timeline(self, incident_id: str) -> Dict[str, Any]:
        inc = self.db.scalar(
            select(IncidentRecord)
            .options(selectinload(IncidentRecord.timeline_events))
            .where(
                IncidentRecord.analysis_run_id == self.analysis_run_id,
                IncidentRecord.incident_id == incident_id,
            )
        )
        if inc is None:
            return {"error": f"Incident '{incident_id}' not found in this run."}
        events = sorted(inc.timeline_events, key=lambda e: e.sequence_index)
        return {
            "incident_id": inc.incident_id,
            "title": inc.title,
            "timeline": [
                {
                    "sequence_index": e.sequence_index,
                    "timestamp": e.timestamp,
                    "log_id": e.log_id,
                    "service": e.service,
                    "component": e.component,
                    "level": e.level,
                    "request_id": e.request_id,
                    "evidence_status": e.evidence_status,
                    "summary": redact_sensitive_line(e.summary, 200),
                }
                for e in events[:30]
            ],
        }

    def get_correlation_graph(self, incident_id: Optional[str] = None) -> Dict[str, Any]:
        stmt = select(IncidentRecord).options(selectinload(IncidentRecord.relationships)).where(
            IncidentRecord.analysis_run_id == self.analysis_run_id
        )
        if incident_id:
            stmt = stmt.where(IncidentRecord.incident_id == incident_id)
        rows = self.db.scalars(stmt).all()
        return {
            "incidents": [
                {
                    "incident_id": r.incident_id,
                    "relationships": [
                        {
                            "source": rel.source_node,
                            "target": rel.target_node,
                            "relationship_type": rel.relationship_type,
                            "evidence_status": rel.evidence_status,
                            "score": rel.relationship_score,
                            "time_delta_seconds": rel.time_delta_seconds,
                            "explanation": rel.explanation,
                            "evidence_refs": rel.evidence_refs[:4],
                        }
                        for rel in r.relationships[:25]
                    ],
                }
                for r in rows[:5]
            ]
        }

    def get_predictions(self, service: Optional[str] = None) -> Dict[str, Any]:
        stmt = select(PredictionRecord).where(PredictionRecord.analysis_run_id == self.analysis_run_id)
        if service:
            stmt = stmt.where(PredictionRecord.affected_service == service)
        rows = self.db.scalars(stmt.order_by(PredictionRecord.risk_score.desc())).all()
        return {
            "note": "Scores represent heuristic_risk (0-100), not calibrated failure probabilities.",
            "items": [
                {
                    "prediction_id": p.prediction_id,
                    "service": p.affected_service,
                    "prediction_type": p.prediction_type,
                    "predicted_issue": p.predicted_issue,
                    "risk_level": p.risk_level,
                    "risk_score": p.risk_score,
                    "score_type": p.score_type,
                    "forecast_horizon_minutes": p.forecast_horizon_minutes,
                    "model_used": p.model_used,
                    "confidence_rationale": p.confidence_rationale,
                    "supporting_log_ids": (p.supporting_log_ids or [])[:6],
                    "supporting_anomaly_ids": p.supporting_anomaly_ids or [],
                    "limitations": p.limitations,
                    "validation_status": p.validation_status,
                }
                for p in rows
            ],
        }

    def get_forecast_metrics(
        self, service: Optional[str] = None, metric_name: Optional[str] = None
    ) -> Dict[str, Any]:
        stmt = select(MetricForecastRecord).where(MetricForecastRecord.analysis_run_id == self.analysis_run_id)
        if service:
            stmt = stmt.where(MetricForecastRecord.service == service)
        if metric_name:
            stmt = stmt.where(MetricForecastRecord.metric_name == metric_name)
        rows = self.db.scalars(stmt).all()
        return {
            "items": [
                {
                    "service": f.service,
                    "metric_name": f.metric_name,
                    "model_name": f.model_name,
                    "threshold_value": f.threshold_value,
                    "predicted_breach_timestamp": f.predicted_breach_timestamp,
                    "backtest_mae": f.backtest_mae,
                    "backtest_rmse": f.backtest_rmse,
                    "forecast_points": f.forecast_points,
                }
                for f in rows[:15]
            ]
        }

    def get_recommendations(
        self,
        priority: Optional[str] = None,
        incident_id: Optional[str] = None,
        prediction_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        stmt = select(RecommendationRecord).where(RecommendationRecord.analysis_run_id == self.analysis_run_id)
        if priority:
            stmt = stmt.where(RecommendationRecord.priority == priority)
        if incident_id:
            stmt = stmt.where(RecommendationRecord.incident_id == incident_id)
        if prediction_id:
            stmt = stmt.where(RecommendationRecord.prediction_id == prediction_id)
        rows = self.db.scalars(stmt.order_by(RecommendationRecord.recommendation_id.asc())).all()
        return {
            "items": [
                {
                    "recommendation_id": r.recommendation_id,
                    "incident_id": r.incident_id,
                    "prediction_id": r.prediction_id,
                    "priority": r.priority,
                    "action_type": r.action_type,
                    "action": r.action,
                    "justification": r.justification,
                    "expected_impact": r.expected_impact,
                    "preconditions": r.preconditions,
                    "verification_steps": r.verification_steps,
                    "requires_human_approval": r.requires_human_approval,
                    "supporting_log_ids": (r.supporting_log_ids or [])[:5],
                    "validation_status": r.validation_status,
                }
                for r in rows
            ]
        }

    def query_metric_history(
        self,
        service: Optional[str] = None,
        metric_name: str = "error_rate",
        limit: int = 30,
    ) -> Dict[str, Any]:
        fp = self._features_path()
        if not fp:
            return {"error": "Window features parquet unavailable for this run."}
        rows = load_causal_window_rows(fp, cutoff_timestamp=self.cutoff_timestamp)
        if service:
            rows = [r for r in rows if r.get("service") == service]
        if not rows:
            return {"metric": metric_name, "service": service, "points": []}
        # Check if requested metric genuinely exists in schema/rows
        sample_keys = set(rows[0].keys())
        if metric_name not in sample_keys:
            return {
                "metric": metric_name,
                "available": False,
                "reason": f"Metric '{metric_name}' was not measured or extracted in this dataset.",
                "available_metrics": sorted(k for k in sample_keys if k.endswith(("_rate", "_count", "_ms"))),
            }
        # Pick smallest window_seconds available
        w0 = min(int(r["window_seconds"]) for r in rows)
        filtered = [r for r in rows if int(r["window_seconds"]) == w0][-min(limit, 80) :]
        return {
            "service": service or "all",
            "window_seconds": w0,
            "metric": metric_name,
            "points": [
                {"window_start": r["window_start"], "service": r["service"], "value": r.get(metric_name)}
                for r in filtered
            ],
        }

    def compare_with_baseline(
        self, service: Optional[str] = None, metric_name: Optional[str] = None
    ) -> Dict[str, Any]:
        stmt = select(BaselineVersionRecord).where(BaselineVersionRecord.analysis_run_id == self.analysis_run_id)
        if service:
            stmt = stmt.where(BaselineVersionRecord.service == service)
        baselines = self.db.scalars(stmt).all()
        fp = self._features_path()
        cur_rows = load_causal_window_rows(fp, cutoff_timestamp=self.cutoff_timestamp) if fp else []

        comparisons: List[Dict[str, Any]] = []
        for b in baselines[:6]:
            svc_rows = [r for r in cur_rows if r["service"] == b.service and int(r["window_seconds"]) == b.window_seconds]
            latest = svc_rows[-1] if svc_rows else {}
            stats = dict(b.feature_stats or {})
            target_metrics = [metric_name] if metric_name else ["error_rate", "latency_mean_ms", "latency_p95_ms", "http_5xx_rate"]
            deltas: Dict[str, Any] = {}
            for m in target_metrics:
                if not m:
                    continue
                b_stat = stats.get(m)
                obs = latest.get(m)
                if b_stat is None and obs is None:
                    continue
                deltas[m] = {
                    "baseline_median": b_stat.get("median") if b_stat else None,
                    "baseline_p95": b_stat.get("p95") if b_stat else None,
                    "latest_observed": obs,
                }
            comparisons.append(
                {
                    "service": b.service,
                    "window_seconds": b.window_seconds,
                    "reference_type": b.reference_type,
                    "metrics": deltas,
                    "limitations": b.limitations,
                }
            )
        return {"comparisons": comparisons}

    def search_logs(
        self,
        query: str = "",
        service: Optional[str] = None,
        level: Optional[str] = None,
        limit: int = 12,
    ) -> Dict[str, Any]:
        ep = self._enriched_path()
        if not ep:
            return {"items": [], "note": "Enriched log parquet unavailable."}
        con = duckdb.connect(database=":memory:")
        clauses: List[str] = []
        params: List[Any] = []
        if self.cutoff_timestamp:
            clauses.append("(timestamp = '' OR timestamp <= ?)")
            params.append(self.cutoff_timestamp)
        if service:
            clauses.append("service = ?")
            params.append(service)
        if level:
            clauses.append("level = ?")
            params.append(level.upper())
        if query:
            clauses.append("LOWER(raw_log) LIKE ?")
            params.append(f"%{query.lower()}%")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        pq_str = str(ep).replace("'", "''")
        cur = con.execute(
            "SELECT log_id, timestamp, service, component, level, status_code, request_id, raw_log "
            f"FROM read_parquet('{pq_str}') {where_sql} "
            "ORDER BY CASE WHEN level IN ('CRITICAL','ERROR') OR COALESCE(status_code,0)>=500 THEN 0 ELSE 1 END, timestamp DESC "
            f"LIMIT {min(int(limit), 25)}",
            params,
        )
        rows = cur.fetchall()
        con.close()
        return {
            "items": [
                {
                    "log_id": str(r[0]),
                    "timestamp": str(r[1] or ""),
                    "service": str(r[2] or ""),
                    "component": str(r[3] or ""),
                    "level": str(r[4] or ""),
                    "status_code": r[5],
                    "request_id": str(r[6] or ""),
                    "raw_log": redact_sensitive_line(str(r[7] or ""), 240),
                }
                for r in rows
            ]
        }

    def trace_request(self, request_id: str) -> Dict[str, Any]:
        ep = self._enriched_path()
        if not ep:
            return {"request_id": request_id, "events": []}
        res = trace_request_id(ep, request_id, csv_path=self._csv_path(), cutoff_timestamp=self.cutoff_timestamp, limit=25)
        for ev in res.get("events", []):
            ev["raw_log"] = redact_sensitive_line(str(ev.get("raw_log") or ""), 220)
        return res

    def trace_resource(self, resource_id: str) -> Dict[str, Any]:
        ep = self._enriched_path()
        if not ep:
            return {"resource_id": resource_id, "events": []}
        res = trace_resource_id(ep, resource_id, csv_path=self._csv_path(), cutoff_timestamp=self.cutoff_timestamp, limit=25)
        for ev in res.get("events", []):
            ev["raw_log"] = redact_sensitive_line(str(ev.get("raw_log") or ""), 220)
        return res

    def search_similar_events(self, query_text: str, top_k: int = 5) -> Dict[str, Any]:
        emp = self._embeddings_path()
        if not emp:
            return {"hits": [], "note": "Template embeddings artifact unavailable."}
        hits = search_similar_templates(query_text, emp, top_k=min(top_k, 10))
        return {"hits": hits}

    def get_evidence(
        self, anomaly_id: Optional[str] = None, log_ids: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        ids: List[str] = list(log_ids or [])
        if anomaly_id:
            af = self.db.scalar(
                select(AnomalyFinding).where(
                    AnomalyFinding.analysis_run_id == self.analysis_run_id,
                    AnomalyFinding.anomaly_id == anomaly_id,
                )
            )
            if af:
                ids.extend(af.supporting_log_ids or [])
        cp = self._csv_path()
        if not cp:
            return {"evidence": []}
        chk = verify_log_ids_in_csv(cp, ids[:15])
        rows = [
            {
                **r,
                "raw_log": redact_sensitive_line(r["raw_log"], 260),
            }
            for r in chk["evidence_rows"]
            if not (self.cutoff_timestamp and r.get("timestamp") and r["timestamp"] > self.cutoff_timestamp)
        ]
        return {"verified_ids": chk["verified_ids"], "evidence": rows}

    def get_agent_execution_trace(self, agent_name: Optional[str] = None) -> Dict[str, Any]:
        stmt = select(AgentExecutionTrace).where(AgentExecutionTrace.analysis_run_id == self.analysis_run_id)
        if agent_name:
            stmt = stmt.where(AgentExecutionTrace.agent_name == agent_name)
        rows = self.db.scalars(stmt.order_by(AgentExecutionTrace.started_at.asc())).all()
        return {
            "steps": [
                {
                    "agent_name": t.agent_name,
                    "status": t.status,
                    "decision_summary": t.decision_summary,
                    "findings_produced": t.findings_produced,
                    "latency_ms": t.latency_ms,
                }
                for t in rows
            ]
        }
