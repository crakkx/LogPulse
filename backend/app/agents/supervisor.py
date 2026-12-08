"""Supervisor Agent: investigation planning, conditional routing, parallel dispatch, and guarded termination."""
import json
from typing import Any, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents.contracts.schemas import AnalysisScope, SupervisorDecision
from app.core.config import get_settings
from app.llm.providers.base import BaseLLMProvider, LLMProviderError
from app.llm.providers.factory import get_llm_provider
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer


def run_supervisor_node(
    state: AnalysisState,
    db: Session,
    tracer: AgentTracer,
    provider: Optional[BaseLLMProvider] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    analysis_run_id = state["analysis_run_id"]
    iteration = int(state.get("iteration_count") or 0) + 1
    retry_counts = dict(state.get("retry_counts") or {})
    completed_tasks = set(state.get("completed_tasks") or [])
    max_reinvest = int((state.get("config") or {}).get("max_reinvestigations", settings.max_reinvestigations))

    trace = tracer.start_agent_execution(
        agent_name="supervisor",
        task_type="orchestrate_investigation",
        attempt_number=iteration,
        input_summary={
            "iteration": iteration,
            "completed_tasks": sorted(completed_tasks),
            "retry_counts": retry_counts,
        },
    )

    if tracer.check_cancelled():
        decision = SupervisorDecision(
            action="finalize",
            selected_agents=[],
            decision_summary="Analysis cancelled by user request.",
            status="cancelled",
        )
        ev = tracer.finish_agent_execution(
            trace, status="cancelled", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
        )
        return {
            "supervisor_decision": decision.model_dump(),
            "iteration_count": iteration,
            "status": "cancelled",
            "agent_trace": [ev],
        }

    if iteration > settings.max_agent_iterations or int(state.get("tool_call_count") or 0) >= settings.max_tool_calls:
        decision = SupervisorDecision(
            action="finalize",
            selected_agents=[],
            decision_summary="Bounded iteration or tool-call budget reached; finalizing with current verified evidence.",
            status="completed_with_limitations",
        )
        ev = tracer.finish_agent_execution(
            trace, status="completed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
        )
        return {
            "supervisor_decision": decision.model_dump(),
            "iteration_count": iteration,
            "status": "completed_with_limitations",
            "agent_trace": [ev],
        }

    # 1. Ingestion required if parsed CSV or schema_profile not ready
    if not state.get("parsed_artifact_ref") or not state.get("schema_profile"):
        decision = SupervisorDecision(
            action="run_ingestion",
            selected_agents=["ingestion"],
            decision_summary="No verified parsed CSV & schema profile in state; dispatching Ingestion Intelligence Agent.",
            status="continue",
        )
        tracer.update_run_phase("running", "ingestion", 15.0)
        ev = tracer.finish_agent_execution(
            trace, status="completed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
        )
        return {
            "supervisor_decision": decision.model_dump(),
            "iteration_count": iteration,
            "agent_trace": [ev],
        }

    # 2. If ingestion failed completely, terminate safely
    if state.get("ingestion_result", {}).get("status") == "failed":
        decision = SupervisorDecision(
            action="finalize",
            selected_agents=[],
            decision_summary="Ingestion failed; terminating analysis safely without fabricated findings.",
            status="failed",
        )
        ev = tracer.finish_agent_execution(
            trace, status="failed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
        )
        return {
            "supervisor_decision": decision.model_dump(),
            "iteration_count": iteration,
            "status": "failed",
            "agent_trace": [ev],
        }

    # 3. Check if targeted reinvestigation was requested by Evidence & Insight Agent
    reinvest_reqs = list(state.get("reinvestigation_requests") or [])
    if reinvest_reqs:
        req = reinvest_reqs[0]
        target = str(req.get("target_agent") or "log_analysis")
        if (
            target in ("log_analysis", "metric_intelligence", "correlation", "prediction", "recommendation")
            and retry_counts.get(target, 0) < max_reinvest
        ):
            decision = SupervisorDecision(
                action="reinvestigate",
                selected_agents=[target],  # type: ignore[list-item]
                decision_summary=f"Targeted reinvestigation dispatched to {target}: {req.get('task', '')}",
                target_reinvestigation_agent=target,  # type: ignore[arg-type]
                reinvestigation_task=str(req.get("task") or ""),
                missing_evidence=[str(req.get("task") or "")],
                status="continue",
            )
            tracer.update_run_phase("running", f"reinvestigating_{target}", 82.0)
            ev = tracer.finish_agent_execution(
                trace,
                status="completed",
                decision_summary=decision.decision_summary,
                routing_decision=decision.model_dump(),
                evidence_requested=[req],
            )
            return {
                "supervisor_decision": decision.model_dump(),
                "dispatched_branches": [target],
                "reinvestigation_requests": reinvest_reqs[1:],
                "retry_counts": {target: retry_counts.get(target, 0) + 1},
                "iteration_count": iteration,
                "agent_trace": [ev],
            }

    # 4. Dispatch initial parallel specialist analysis if not done yet
    if "log_analysis" not in completed_tasks and "metric_intelligence" not in completed_tasks:
        schema_prof = state.get("schema_profile") or {}
        ts_cov = float(schema_prof.get("timestamp_coverage_pct") or 0.0)
        total_recs = int(schema_prof.get("total_records") or 0)
        services = [s["service"] for s in (schema_prof.get("services") or [])][:10]
        avail_metrics = [
            "error_rate",
            "warning_rate",
            *list((schema_prof.get("canonical_metrics") or {}).keys()),
            *list((schema_prof.get("dynamic_metrics") or {}).keys()),
        ]
        if "status_code" in avail_metrics:
            avail_metrics.extend(["http_4xx_rate", "http_5xx_rate"])

        cfg_windows = (state.get("config") or {}).get("window_seconds") or settings.parsed_window_sizes
        selected: List[Any] = ["log_analysis"]
        skipped: List[Dict[str, str]] = []
        if ts_cov > 0.0 and total_recs >= 2:
            selected.append("metric_intelligence")
        else:
            skipped.append(
                {
                    "method": "metric_intelligence_agent",
                    "reason": f"Insufficient timestamped records (timestamp_coverage={ts_cov}%, records={total_recs}); running semantic Log Analysis only.",
                }
            )

        decision = SupervisorDecision(
            action="dispatch_analysis_agents",
            selected_agents=selected,
            decision_summary=(
                f"Dispatching {', '.join(selected)} concurrently for {state.get('dataset_id')} "
                f"({total_recs} records, {len(services)} services, ts_coverage={ts_cov}%)."
            ),
            analysis_scope=AnalysisScope(
                services=services,
                window_candidates_seconds=[int(w) for w in cfg_windows],
                metrics=list(dict.fromkeys(avail_metrics)),
            ),
            status="continue",
        )

        # Optional LLM planning refinement constrained by deterministic guardrails
        llm_model_used: Optional[str] = None
        prompt_tok = comp_tok = total_tok = None
        llm_calls_inc = 0
        if (state.get("config") or {}).get("use_llm_planning", True) and total_recs > 0:
            try:
                prov = provider or get_llm_provider()
                plan_ctx = {
                    "dataset": state.get("dataset_id"),
                    "run_id": state.get("run_id"),
                    "total_records": total_recs,
                    "services": services,
                    "timestamp_coverage_pct": ts_cov,
                    "available_canonical_metrics": list((schema_prof.get("canonical_metrics") or {}).keys()),
                    "available_dynamic_metrics": list((schema_prof.get("dynamic_metrics") or {}).keys()),
                    "allowed_agents": selected,
                    "candidate_windows_seconds": cfg_windows,
                }
                comp = prov.generate_json(
                    [
                        {
                            "role": "system",
                            "content": (
                                "You are the LogPulse Day 1 Supervisor Agent. Create a concise investigation plan "
                                "selecting from `allowed_agents` and `available_*_metrics`. Never select metrics not present in context. "
                                "Return JSON matching: {\"selected_agents\": [...], \"decision_summary\": \"...\", \"metrics\": [...], \"window_candidates_seconds\": [...]}"
                            ),
                        },
                        {"role": "user", "content": json.dumps(plan_ctx)},
                    ]
                )
                llm_calls_inc = 1
                llm_model_used = f"{comp.provider}/{comp.model}"
                prompt_tok = comp.prompt_tokens
                comp_tok = comp.completion_tokens
                total_tok = comp.total_tokens
                raw = comp.parsed_json
                # Deterministic guardrails: enforce allowlists & real schema fields only
                valid_agents = [a for a in (raw.get("selected_agents") or []) if a in selected]
                if valid_agents:
                    decision.selected_agents = valid_agents  # type: ignore[assignment]
                valid_metrics = [m for m in (raw.get("metrics") or []) if m in avail_metrics]
                if valid_metrics:
                    decision.analysis_scope.metrics = valid_metrics
                if isinstance(raw.get("decision_summary"), str) and len(raw["decision_summary"]) >= 5:
                    decision.decision_summary = raw["decision_summary"][:600]
            except (LLMProviderError, ValidationError, Exception):
                pass

        tracer.update_run_phase("running", "parallel_specialist_analysis", 40.0)
        ev = tracer.finish_agent_execution(
            trace,
            status="completed",
            decision_summary=decision.decision_summary,
            routing_decision=decision.model_dump(),
            llm_model=llm_model_used,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            total_tokens=total_tok,
        )
        return {
            "supervisor_decision": decision.model_dump(),
            "analysis_plan": decision.analysis_scope.model_dump(),
            "dispatched_branches": list(decision.selected_agents),
            "skipped_methods": skipped,
            "iteration_count": iteration,
            "llm_call_count": llm_calls_inc,
            "agent_trace": [ev],
        }

    # 5. Run Evidence & Insight Agent if analysis finished and evidence review hasn't completed since last update
    if "evidence_insight" not in completed_tasks or state.get("_needs_revalidation"):
        decision = SupervisorDecision(
            action="run_evidence_review",
            selected_agents=["evidence_insight"],
            decision_summary="Specialist branches completed; dispatching Evidence and Insight Agent for deterministic verification.",
            status="continue",
        )
        tracer.update_run_phase("running", "evidence_verification", 75.0)
        ev = tracer.finish_agent_execution(
            trace, status="completed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
        )
        return {
            "supervisor_decision": decision.model_dump(),
            "iteration_count": iteration,
            "agent_trace": [ev],
        }

    # 6. Day 2 Multi-Agent Orchestration when enabled (Correlation, Prediction, Recommendation, Day 2 Review)
    enable_day2 = bool(
        (state.get("config") or {}).get("enable_day2")
        or state.get("investigation_mode") in ("day2", "replay")
    )
    if enable_day2:
        schema_prof = state.get("schema_profile") or {}
        ts_cov = float(schema_prof.get("timestamp_coverage_pct") or 0.0)
        total_recs = int(schema_prof.get("total_records") or 0)
        verified_anoms = list(state.get("verified_anomalies") or [])

        # 6a. Dispatch Correlation + Prediction (concurrently when both applicable, or skip cleanly)
        if "correlation" not in completed_tasks or "prediction" not in completed_tasks:
            day2_selected: List[Any] = []
            day2_skipped: List[Dict[str, str]] = []
            auto_completed: List[str] = []

            if "correlation" not in completed_tasks:
                if verified_anoms:
                    day2_selected.append("correlation")
                else:
                    day2_skipped.append(
                        {"method": "correlation_agent", "reason": "No verified Day 1 anomalies present to correlate."}
                    )
                    auto_completed.append("correlation")

            if "prediction" not in completed_tasks:
                if ts_cov > 0.0 and total_recs >= 4:
                    day2_selected.append("prediction")
                else:
                    day2_skipped.append(
                        {
                            "method": "prediction_agent",
                            "reason": f"Insufficient timestamped history for forecasting (ts_coverage={ts_cov}%, records={total_recs}).",
                        }
                    )
                    auto_completed.append("prediction")

            if day2_selected:
                decision = SupervisorDecision(
                    action="dispatch_day2_correlation_prediction",
                    selected_agents=day2_selected,
                    decision_summary=(
                        f"Dispatching Day 2 specialist branch(es) [{', '.join(day2_selected)}] "
                        f"for {len(verified_anoms)} verified anomalies ({total_recs} records)."
                    ),
                    status="continue",
                )
                tracer.update_run_phase("running", "day2_correlation_prediction", 78.0)
                ev = tracer.finish_agent_execution(
                    trace,
                    status="completed",
                    decision_summary=decision.decision_summary,
                    routing_decision=decision.model_dump(),
                )
                return {
                    "supervisor_decision": decision.model_dump(),
                    "dispatched_branches": day2_selected,
                    "skipped_methods": day2_skipped,
                    "completed_tasks": auto_completed,
                    "iteration_count": iteration,
                    "agent_trace": [ev],
                }
            elif auto_completed:
                # Both correlation & prediction skipped (e.g. completely benign dataset without timestamps)
                ev = tracer.finish_agent_execution(
                    trace,
                    status="completed",
                    decision_summary="Skipped correlation & prediction cleanly due to empty anomaly/history prerequisites.",
                )
                return {
                    "skipped_methods": day2_skipped,
                    "completed_tasks": auto_completed,
                    "iteration_count": iteration,
                    "agent_trace": [ev],
                }

        # 6b. Recommendation Agent: run when incidents, elevated risks, OR ongoing verified anomalies exist
        if "recommendation" not in completed_tasks:
            incidents = list(state.get("incident_groups") or [])
            predictions = list(state.get("predictions") or [])
            elevated_preds = [
                p
                for p in predictions
                if p.get("prediction_type") in ("forecast_threshold_breach", "emerging_risk")
                and p.get("risk_level") in ("high", "medium")
            ]
            if incidents or elevated_preds or verified_anoms:
                decision = SupervisorDecision(
                    action="run_recommendation",
                    selected_agents=["recommendation"],
                    decision_summary=(
                        f"Dispatching Recommendation Agent across {len(incidents)} incident(s) and "
                        f"{len(elevated_preds)} elevated prediction(s)."
                    ),
                    status="continue",
                )
                tracer.update_run_phase("running", "recommendation_generation", 86.0)
                ev = tracer.finish_agent_execution(
                    trace, status="completed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
                )
                return {
                    "supervisor_decision": decision.model_dump(),
                    "iteration_count": iteration,
                    "agent_trace": [ev],
                }
            else:
                ev = tracer.finish_agent_execution(
                    trace,
                    status="completed",
                    decision_summary="No verified incidents or elevated risks; skipping forced recommendations.",
                )
                return {
                    "skipped_methods": [
                        {
                            "method": "recommendation_agent",
                            "reason": "No meaningful incidents, verified anomalies, or elevated risks detected.",
                        }
                    ],
                    "completed_tasks": ["recommendation"],
                    "iteration_count": iteration,
                    "agent_trace": [ev],
                }

        # 6c. Independent Day 2 Evidence & Insight Verification + Final Report
        if "day2_review" not in completed_tasks or state.get("_needs_day2_revalidation"):
            decision = SupervisorDecision(
                action="run_day2_review",
                selected_agents=["evidence_insight"],
                decision_summary="Dispatching Evidence & Insight Agent to independently verify Day 2 incidents, forecasts, and recommendations.",
                status="continue",
            )
            tracer.update_run_phase("running", "day2_evidence_review", 92.0)
            ev = tracer.finish_agent_execution(
                trace, status="completed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
            )
            return {
                "supervisor_decision": decision.model_dump(),
                "iteration_count": iteration,
                "agent_trace": [ev],
            }

    # 7. All done -> Finalize
    has_lims = bool(state.get("limitations") or state.get("unresolved_findings"))
    term_status = "completed_with_limitations" if has_lims else "completed"
    decision = SupervisorDecision(
        action="finalize",
        selected_agents=[],
        decision_summary=(
            f"Investigation complete ({term_status}). Verified {len(state.get('verified_anomalies') or [])} anomalies"
            + (
                f", {len(state.get('incident_groups') or [])} incidents, {len(state.get('predictions') or [])} predictions, "
                f"{len(state.get('recommendations') or [])} recommendations."
                if enable_day2
                else "."
            )
        ),
        status=term_status,  # type: ignore[arg-type]
    )
    ev = tracer.finish_agent_execution(
        trace, status="completed", decision_summary=decision.decision_summary, routing_decision=decision.model_dump()
    )
    return {
        "supervisor_decision": decision.model_dump(),
        "status": term_status,
        "iteration_count": iteration,
        "agent_trace": [ev],
    }
