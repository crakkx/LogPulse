"""Evidence and Insight Agent: hybrid candidate scoring, deterministic validation, targeted reinvestigation, and Day 1 reporting."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.contracts.schemas import CandidateAnomaly
from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider
from app.models.analysis import (
    AgentExecutionTrace,
    AgentToolCall,
    AnalysisRun,
    AnomalyEvidence,
    AnomalyFinding,
    Day1Report,
    ValidationResultRecord,
)
from app.orchestration.state import AnalysisState
from app.services.anomaly_detection.scoring import combine_candidate_anomalies
from app.services.observability.tracer import AgentTracer
from app.services.reporting.day1_report import generate_day1_reports
from app.tools.evidence_tools import EvidenceVerificationToolkit


def run_evidence_insight_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    analysis_run_id = state["analysis_run_id"]
    run_dir = settings.analysis_dir / analysis_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    attempt_num = int((state.get("retry_counts") or {}).get("evidence_insight", 0)) + 1
    trace = tracer.start_agent_execution(
        agent_name="evidence_insight",
        task_type="verify_anomalies_and_synthesize",
        parent_task="supervisor",
        attempt_number=attempt_num,
        input_summary={
            "event_findings": len(state.get("event_findings") or []),
            "metric_findings": len(state.get("metric_findings") or []),
        },
    )

    toolkit = EvidenceVerificationToolkit(tracer=tracer, trace_id=trace.id)
    csv_path = Path(state["parsed_artifact_ref"])
    enriched_path = Path(state.get("enriched_logs_ref") or (run_dir / "enriched_logs.parquet"))
    features_path = Path(state.get("window_features_ref") or (run_dir / "window_features.parquet"))
    baselines_path = Path(state.get("baselines_ref") or (run_dir / "baselines.json"))
    baselines_payload = (
        json.loads(baselines_path.read_text(encoding="utf-8"))
        if baselines_path.exists()
        else {"reference_type": "none", "baselines": {}}
    )

    # 1. Combine specialist outputs into ranked candidate anomalies
    candidates: List[CandidateAnomaly] = combine_candidate_anomalies(
        dataset=str(state.get("dataset_id") or "unknown"),
        run_id=str(state.get("run_id") or ""),
        event_findings=list(state.get("event_findings") or []),
        metric_findings=list(state.get("metric_findings") or []),
    )

    # 2. Deterministic validation of every candidate (LLM cannot override failed checks)
    verified: List[CandidateAnomaly] = []
    unresolved: List[CandidateAnomaly] = []
    evidence_by_anomaly: Dict[str, List[Dict[str, Any]]] = {}
    verdict_dicts: List[Dict[str, Any]] = []
    reinvest_requests: List[Dict[str, Any]] = []

    retry_counts = dict(state.get("retry_counts") or {})
    max_reinvest = int((state.get("config") or {}).get("max_reinvestigations", settings.max_reinvestigations))

    for cand in candidates:
        res = toolkit.check_anomaly_support(
            candidate=cand,
            csv_path=csv_path,
            enriched_parquet_path=enriched_path,
            features_parquet_path=features_path,
            baselines_payload=baselines_payload,
        )
        verdict = res["verdict"]
        ev_rows = res["evidence_rows"]
        verdict_dicts.append(verdict.model_dump())

        if verdict.validation_status == "verified":
            cand.validation_status = "verified"
            verified.append(cand)
            evidence_by_anomaly[cand.anomaly_id] = ev_rows
        else:
            # Check if we can request targeted reinvestigation
            req = verdict.requested_reinvestigation
            if (
                req is not None
                and retry_counts.get(req.target_agent, 0) < max_reinvest
            ):
                cand.validation_status = "insufficient_evidence"
                reinvest_requests.append(req.model_dump())
            else:
                # Retry limit exhausted: explicitly preserve as unverified (never promote silently!)
                cand.validation_status = "unverified"
                cand.limitations = list(
                    dict.fromkeys([*cand.limitations, *verdict.unsupported_claims])
                )
            unresolved.append(cand)
            evidence_by_anomaly[cand.anomaly_id] = ev_rows

    # If reinvestigation is needed & budget remains, return early so Supervisor invokes ONLY targeted specialist
    if reinvest_requests:
        target = reinvest_requests[0]["target_agent"]
        summary = (
            f"Validation identified {len(unresolved)} candidate(s) with insufficient evidence; "
            f"requesting targeted reinvestigation from '{target}'."
        )
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=summary,
            findings_produced=len(verified),
            evidence_requested=reinvest_requests[:3],
            validation_result={"verified": len(verified), "insufficient_evidence": len(unresolved)},
        )
        return {
            "anomaly_candidates": [c.model_dump() for c in candidates],
            "verified_anomalies": [c.model_dump() for c in verified],
            "unresolved_findings": [c.model_dump() for c in unresolved],
            "validation_results": verdict_dicts,
            "reinvestigation_requests": [reinvest_requests[0]],
            "_needs_revalidation": False,
            "retry_counts": {"evidence_insight": attempt_num},
            "completed_tasks": ["evidence_insight"],
            "agent_trace": [ev],
        }

    # 3. Rank final verified anomalies
    ranked_verified = toolkit.rank_anomalies(verified)
    verified_dicts = [c.model_dump() for c in ranked_verified]
    unresolved_dicts = [c.model_dump() for c in unresolved]

    # 4. Persist Anomalies, Evidence, ValidationResults in PostgreSQL (clear prior provisional rows on final pass)
    prior_anoms = db.scalars(
        select(AnomalyFinding).where(AnomalyFinding.analysis_run_id == analysis_run_id)
    ).all()
    for pa in prior_anoms:
        db.delete(pa)
    db.flush()

    for cand_dict in [*verified_dicts, *unresolved_dicts]:
        af = AnomalyFinding(
            analysis_run_id=analysis_run_id,
            anomaly_id=cand_dict["anomaly_id"],
            dataset=cand_dict["dataset"],
            run_id=cand_dict["run_id"],
            title=cand_dict["title"],
            anomaly_type=cand_dict["anomaly_type"],
            affected_service=cand_dict["affected_service"],
            affected_component=cand_dict["affected_component"],
            window_start=cand_dict.get("window_start"),
            window_end=cand_dict.get("window_end"),
            severity=cand_dict["severity"],
            anomaly_score=cand_dict["anomaly_score"],
            detected_by=cand_dict["detected_by"],
            metrics=cand_dict["metrics"],
            supporting_log_ids=cand_dict["supporting_log_ids"],
            evidence_summary=cand_dict["evidence_summary"],
            early_warning_signal=cand_dict["early_warning_signal"],
            validation_status=cand_dict["validation_status"],
            limitations=cand_dict["limitations"],
            raw_candidate=cand_dict,
        )
        db.add(af)
        db.flush()
        for erow in evidence_by_anomaly.get(cand_dict["anomaly_id"], []):
            db.add(
                AnomalyEvidence(
                    anomaly_finding_id=af.id,
                    log_id=erow["log_id"],
                    source_file=erow["source_file"],
                    line_number=erow["line_number"],
                    timestamp=erow.get("timestamp"),
                    service=erow.get("service"),
                    component=erow.get("component"),
                    level=erow.get("level"),
                    raw_log=erow["raw_log"],
                )
            )

    for vdict in verdict_dicts:
        db.add(
            ValidationResultRecord(
                analysis_run_id=analysis_run_id,
                anomaly_id=vdict["anomaly_id"],
                validation_status=vdict["validation_status"],
                verified_claims=vdict["verified_claims"],
                unsupported_claims=vdict["unsupported_claims"],
                requested_reinvestigation=vdict.get("requested_reinvestigation"),
                attempt_number=attempt_num,
            )
        )
    db.commit()

    # 5. Export required JSON & Markdown artifacts
    anomalies_json_path = run_dir / "anomalies.json"
    evidence_json_path = run_dir / "evidence.json"
    summary_json_path = run_dir / "day1_summary.json"
    summary_md_path = run_dir / "day1_summary.md"
    trace_json_path = run_dir / "agent_trace.json"

    anomalies_json_path.write_text(
        json.dumps({"verified": verified_dicts, "unresolved": unresolved_dicts}, indent=2),
        encoding="utf-8",
    )
    evidence_json_path.write_text(json.dumps(evidence_by_anomaly, indent=2), encoding="utf-8")

    ev_finish = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=f"Verified {len(verified_dicts)} anomalies; {len(unresolved_dicts)} unresolved findings.",
        findings_produced=len(verified_dicts),
        validation_result={"verified": len(verified_dicts), "unresolved": len(unresolved_dicts)},
    )

    # Dump full agent trace JSON from DB
    all_traces = db.scalars(
        select(AgentExecutionTrace)
        .where(AgentExecutionTrace.analysis_run_id == analysis_run_id)
        .order_by(AgentExecutionTrace.started_at.asc())
    ).all()
    all_tools = db.scalars(
        select(AgentToolCall)
        .where(AgentToolCall.analysis_run_id == analysis_run_id)
        .order_by(AgentToolCall.created_at.asc())
    ).all()

    trace_export = [
        {
            "id": tr.id,
            "agent_name": tr.agent_name,
            "status": tr.status,
            "parallel_group": tr.parallel_group,
            "decision_summary": tr.decision_summary,
            "routing_decision": tr.routing_decision,
            "findings_produced": tr.findings_produced,
            "latency_ms": tr.latency_ms,
        }
        for tr in all_traces
    ]
    trace_json_path.write_text(json.dumps({"traces": trace_export, "tool_calls_count": len(all_tools)}, indent=2), encoding="utf-8")

    artifact_paths = {
        **(state.get("artifact_paths") or {}),
        "anomalies_json": str(anomalies_json_path),
        "evidence_json": str(evidence_json_path),
        "agent_trace_json": str(trace_json_path),
        "day1_summary_json": str(summary_json_path),
        "day1_summary_md": str(summary_md_path),
    }

    agent_stats = {
        "total_agent_steps": len(all_traces),
        "total_tool_calls": len(all_tools),
        "llm_calls": int(state.get("llm_call_count") or 0),
        "agents_invoked": sorted({tr.agent_name for tr in all_traces}),
    }

    summary_payload = generate_day1_reports(
        analysis_run_id=analysis_run_id,
        dataset=str(state.get("dataset_id") or "unknown"),
        run_id=str(state.get("run_id") or ""),
        schema_profile=state.get("schema_profile") or {},
        event_summary=state.get("event_summary") or {},
        metric_summary=state.get("metric_summary") or {},
        baselines_payload=baselines_payload,
        verified_anomalies=verified_dicts,
        unresolved_findings=unresolved_dicts,
        evidence_by_anomaly=evidence_by_anomaly,
        limitations=list(state.get("limitations") or []),
        skipped_methods=list(state.get("skipped_methods") or []),
        agent_stats=agent_stats,
        artifact_paths=artifact_paths,
        summary_json_path=summary_json_path,
        summary_md_path=summary_md_path,
        provider=provider,
        use_llm=bool((state.get("config") or {}).get("use_llm_classification", True)),
    )

    existing_report = db.scalar(
        select(Day1Report).where(Day1Report.analysis_run_id == analysis_run_id)
    )
    if existing_report:
        existing_report.summary_json_path = str(summary_json_path)
        existing_report.summary_md_path = str(summary_md_path)
        existing_report.executive_summary = summary_payload["executive_summary"]
        existing_report.summary_payload = summary_payload
    else:
        db.add(
            Day1Report(
                analysis_run_id=analysis_run_id,
                summary_json_path=str(summary_json_path),
                summary_md_path=str(summary_md_path),
                executive_summary=summary_payload["executive_summary"],
                summary_payload=summary_payload,
            )
        )
    db.commit()

    return {
        "anomaly_candidates": [c.model_dump() for c in candidates],
        "verified_anomalies": verified_dicts,
        "unresolved_findings": unresolved_dicts,
        "validation_results": verdict_dicts,
        "reinvestigation_requests": [],
        "_needs_revalidation": False,
        "retry_counts": {"evidence_insight": attempt_num},
        "final_report": summary_payload,
        "artifact_paths": artifact_paths,
        "completed_tasks": ["evidence_insight"],
        "agent_trace": [ev_finish],
    }
