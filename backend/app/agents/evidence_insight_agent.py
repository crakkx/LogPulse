"""Evidence and Insight Agent: hybrid candidate scoring, deterministic validation, targeted reinvestigation, and Day 1 reporting."""
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.contracts.schemas import CandidateAnomaly, Day2ValidationVerdict
from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider
from app.models.analysis import (
    AgentExecutionTrace,
    AgentToolCall,
    AnalysisRun,
    AnomalyEvidence,
    AnomalyFinding,
    Day1Report,
    ValidationResultRecord,
)
from app.models.analysis_day2 import (
    FinalReportRecord,
    IncidentRecord,
    PredictionRecord,
    RecommendationRecord,
    RecommendationValidationRecord,
)
from app.orchestration.state import AnalysisState
from app.services.anomaly_detection.scoring import combine_candidate_anomalies
from app.services.observability.tracer import AgentTracer
from app.services.reporting.day1_report import generate_day1_reports
from app.services.reporting.final_report import generate_unified_final_report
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


def run_day2_review_agent(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    """Independent Day 2 Verification (Correlation, Prediction, Recommendation) + Separate Critic + Final Report."""
    settings = get_settings()
    analysis_run_id = state["analysis_run_id"]
    run_dir = settings.analysis_dir / analysis_run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    cutoff_ts = state.get("cutoff_timestamp") or None

    attempt_num = int((state.get("retry_counts") or {}).get("day2_review", 0)) + 1
    trace = tracer.start_agent_execution(
        agent_name="evidence_insight",
        task_type="verify_day2_intelligence",
        parent_task="supervisor",
        attempt_number=attempt_num,
        input_summary={
            "incidents": len(state.get("incident_groups") or []),
            "predictions": len(state.get("predictions") or []),
            "recommendations": len(state.get("recommendations") or []),
        },
    )

    toolkit = EvidenceVerificationToolkit(tracer=tracer, trace_id=trace.id)
    csv_path = Path(state["parsed_artifact_ref"])
    incidents = [dict(i) for i in (state.get("incident_groups") or [])]
    predictions = [dict(p) for p in (state.get("predictions") or [])]
    recommendations = [dict(r) for r in (state.get("recommendations") or [])]
    risk_assessments = list(state.get("risk_assessments") or [])
    verified_anoms = list(state.get("verified_anomalies") or [])

    ver_anom_ids = {str(a["anomaly_id"]) for a in verified_anoms}
    inc_ids = {str(i["incident_id"]) for i in incidents}
    pred_ids = {str(p["prediction_id"]) for p in predictions}

    verdicts: List[Day2ValidationVerdict] = []
    retry_counts = dict(state.get("retry_counts") or {})
    max_reinvest = int((state.get("config") or {}).get("max_reinvestigations", settings.max_reinvestigations))
    reinvest_queue: List[Dict[str, Any]] = []

    for inc in incidents:
        v = toolkit.check_correlation_support(
            inc, csv_path=csv_path, verified_anomaly_ids=ver_anom_ids, cutoff_timestamp=cutoff_ts
        )
        verdicts.append(v)

    for pred in predictions:
        v = toolkit.check_prediction_support(
            pred, csv_path=csv_path, risk_assessments=risk_assessments, cutoff_timestamp=cutoff_ts
        )
        verdicts.append(v)

    for rec in recommendations:
        v = toolkit.check_recommendation_support(
            rec, csv_path=csv_path, incident_ids=inc_ids, prediction_ids=pred_ids, anomaly_ids=ver_anom_ids
        )
        verdicts.append(v)

    # Optional separate LLM Critic review (strictly additive: CANNOT override failed deterministic checks)
    llm_calls_inc = 0
    llm_model_used: Optional[str] = None
    total_tok: Optional[int] = None
    use_llm = bool((state.get("config") or {}).get("use_llm_classification", True))
    if use_llm and (incidents or predictions or recommendations):
        try:
            prov = provider or get_llm_provider()
            critic_ctx = {
                "incidents": [
                    {"id": i["incident_id"], "title": i["title"], "confidence": i.get("confidence_rationale", "")[:200]}
                    for i in incidents[:4]
                ],
                "predictions": [
                    {"id": p["prediction_id"], "type": p["prediction_type"], "issue": p["predicted_issue"], "rationale": p.get("confidence_rationale", "")[:200]}
                    for p in predictions[:4]
                ],
                "recommendations": [
                    {"id": r["recommendation_id"], "type": r["action_type"], "approval": r["requires_human_approval"], "action": r["action"][:160]}
                    for r in recommendations[:4]
                ],
            }
            comp = prov.generate_json(
                [
                    {
                        "role": "system",
                        "content": (
                            "You are an independent Validation Critic. Flag ONLY clear semantic flaws such as unverified causal proof, "
                            "disguised failure probabilities, or disruptive actions lacking approval. "
                            "Return JSON: {\"flagged_findings\": [{\"finding_id\": \"...\", \"issue\": \"...\"}]}"
                        ),
                    },
                    {"role": "user", "content": json.dumps(critic_ctx)},
                ]
            )
            llm_calls_inc = 1
            llm_model_used = f"{comp.provider}/{comp.model}"
            total_tok = comp.total_tokens
            for item in (comp.parsed_json.get("flagged_findings") or []):
                if not isinstance(item, dict):
                    continue
                fid = str(item.get("finding_id") or "")
                issue = str(item.get("issue") or "").strip()
                if not fid or not issue:
                    continue
                for v in verdicts:
                    if v.finding_id == fid:
                        v.unsupported_claims.append(f"Semantic critic note: {issue[:200]}")
                        v.validation_errors.append("semantic_critic_flag")
                        if v.status == "verified":
                            v.status = "requires_reinvestigation"
                            v.target_agent = (
                                "correlation"
                                if v.finding_type == "correlation"
                                else ("prediction" if v.finding_type == "prediction" else "recommendation")
                            )
                            v.reinvestigation_task = f"Address critic issue on {fid}: {issue[:160]}"
        except (LLMProviderError, Exception):
            pass

    # Map verdicts back to findings + identify eligible targeted reinvestigations
    v_by_id = {v.finding_id: v for v in verdicts}
    for v in verdicts:
        if v.status == "requires_reinvestigation" and v.target_agent:
            if retry_counts.get(v.target_agent, 0) < max_reinvest:
                reinvest_queue.append(
                    {"target_agent": v.target_agent, "task": v.reinvestigation_task or v.finding_id}
                )
            else:
                v.status = "unverified"

    for inc in incidents:
        v = v_by_id.get(inc["incident_id"])
        inc["validation_status"] = v.status if v else "verified"
    for pred in predictions:
        v = v_by_id.get(pred["prediction_id"])
        pred["validation_status"] = v.status if v else "verified"
    for rec in recommendations:
        v = v_by_id.get(rec["recommendation_id"])
        rec["validation_status"] = v.status if v else "verified"

    # Persist validation verdicts and update finding statuses in PostgreSQL/SQLite
    for v in verdicts:
        db.add(
            RecommendationValidationRecord(
                analysis_run_id=analysis_run_id,
                finding_id=v.finding_id,
                finding_type=v.finding_type,
                status=v.status,
                verified_claims=v.verified_claims,
                unsupported_claims=v.unsupported_claims,
                validation_errors=v.validation_errors,
                target_agent=v.target_agent,
                reinvestigation_task=v.reinvestigation_task,
                evidence_required=v.evidence_required,
                attempt_number=attempt_num,
            )
        )

    for rec_row in db.scalars(select(IncidentRecord).where(IncidentRecord.analysis_run_id == analysis_run_id)).all():
        if rec_row.incident_id in v_by_id:
            rec_row.validation_status = v_by_id[rec_row.incident_id].status
    for pred_row in db.scalars(select(PredictionRecord).where(PredictionRecord.analysis_run_id == analysis_run_id)).all():
        if pred_row.prediction_id in v_by_id:
            pred_row.validation_status = v_by_id[pred_row.prediction_id].status
    for rec_item in db.scalars(select(RecommendationRecord).where(RecommendationRecord.analysis_run_id == analysis_run_id)).all():
        if rec_item.recommendation_id in v_by_id:
            rec_item.validation_status = v_by_id[rec_item.recommendation_id].status
    db.commit()

    # If targeted reinvestigation is needed & within retry cap, pause final report & route back cleanly
    if reinvest_queue:
        first_req = reinvest_queue[0]
        ev_re = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=(
                f"Day 2 review flagged validation issue(s); dispatching targeted reinvestigation to '{first_req['target_agent']}'."
            ),
            findings_produced=sum(1 for v in verdicts if v.status == "verified"),
            evidence_requested=reinvest_queue[:3],
            validation_result={
                "verified": sum(1 for v in verdicts if v.status == "verified"),
                "requires_reinvestigation": len(reinvest_queue),
            },
            llm_model=llm_model_used,
            total_tokens=total_tok,
        )
        return {
            "incident_groups": incidents,
            "predictions": predictions,
            "recommendations": recommendations,
            "day2_validation_results": [v.model_dump() for v in verdicts],
            "reinvestigation_requests": [first_req],
            "_needs_day2_revalidation": False,
            "retry_counts": {"day2_review": attempt_num},
            "completed_tasks": ["day2_review"],
            "llm_call_count": llm_calls_inc,
            "agent_trace": [ev_re],
        }

    # Final pass -> write Day 2 JSON updates & generate unified FinalReport JSON + MD
    (run_dir / "correlation_graph.json").write_text(
        json.dumps({"incidents": incidents}, indent=2), encoding="utf-8"
    )
    (run_dir / "predictions.json").write_text(
        json.dumps({"predictions": predictions, "risk_assessments": risk_assessments}, indent=2), encoding="utf-8"
    )
    (run_dir / "recommendations.json").write_text(
        json.dumps({"recommendations": recommendations}, indent=2), encoding="utf-8"
    )

    unresolved_day2 = [
        {"finding_id": v.finding_id, "finding_type": v.finding_type, "unsupported_claims": v.unsupported_claims}
        for v in verdicts
        if v.status == "unverified"
    ]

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
    agent_stats = {
        "total_agent_steps": len(all_traces),
        "total_tool_calls": len(all_tools),
        "llm_calls": int(state.get("llm_call_count") or 0) + llm_calls_inc,
        "agents_invoked": sorted({tr.agent_name for tr in all_traces}),
    }

    final_json_path = run_dir / "final_report.json"
    final_md_path = run_dir / "final_report.md"
    artifact_paths = {
        **(state.get("artifact_paths") or {}),
        "final_report_json": str(final_json_path),
        "final_report_md": str(final_md_path),
    }

    day1_rep_row = db.scalar(select(Day1Report).where(Day1Report.analysis_run_id == analysis_run_id))
    day1_payload = day1_rep_row.summary_payload if day1_rep_row else (state.get("final_report") or {})

    final_payload = generate_unified_final_report(
        analysis_run_id=analysis_run_id,
        dataset=str(state.get("dataset_id") or "unknown"),
        run_id=str(state.get("run_id") or ""),
        investigation_mode=str(state.get("investigation_mode") or "day2"),
        cutoff_timestamp=cutoff_ts,
        day1_summary=day1_payload,
        incidents=incidents,
        predictions=predictions,
        risk_assessments=risk_assessments,
        recommendations=recommendations,
        day2_validations=[v.model_dump() for v in verdicts],
        limitations=list(state.get("limitations") or []),
        skipped_methods=list(state.get("skipped_methods") or []),
        agent_stats=agent_stats,
        artifact_paths=artifact_paths,
        final_json_path=final_json_path,
        final_md_path=final_md_path,
        provider=provider,
        use_llm=use_llm,
    )

    existing_fr = db.scalar(select(FinalReportRecord).where(FinalReportRecord.analysis_run_id == analysis_run_id))
    if existing_fr:
        existing_fr.summary_json_path = str(final_json_path)
        existing_fr.summary_md_path = str(final_md_path)
        existing_fr.executive_summary = final_payload["executive_summary"]
        existing_fr.summary_payload = final_payload
    else:
        db.add(
            FinalReportRecord(
                analysis_run_id=analysis_run_id,
                summary_json_path=str(final_json_path),
                summary_md_path=str(final_md_path),
                executive_summary=final_payload["executive_summary"],
                summary_payload=final_payload,
            )
        )
    db.commit()

    ver_cnt = sum(1 for v in verdicts if v.status == "verified")
    unv_cnt = sum(1 for v in verdicts if v.status == "unverified")
    ev_finish = tracer.finish_agent_execution(
        trace,
        status="completed",
        decision_summary=f"Day 2 verification complete: {ver_cnt} verified, {unv_cnt} explicitly unverified.",
        findings_produced=ver_cnt,
        validation_result={"verified": ver_cnt, "unverified": unv_cnt},
        llm_model=llm_model_used,
        total_tokens=total_tok,
    )

    return {
        "incident_groups": incidents,
        "predictions": predictions,
        "recommendations": recommendations,
        "day2_validation_results": [v.model_dump() for v in verdicts],
        "unresolved_findings": [*list(state.get("unresolved_findings") or []), *unresolved_day2],
        "reinvestigation_requests": [],
        "_needs_day2_revalidation": False,
        "retry_counts": {"day2_review": attempt_num},
        "final_report": final_payload,
        "artifact_paths": artifact_paths,
        "completed_tasks": ["day2_review"],
        "llm_call_count": llm_calls_inc,
        "agent_trace": [ev_finish],
    }
