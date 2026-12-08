"""LangGraph StateGraph construction with parallel fan-out, fan-in barrier, and conditional routing."""
from typing import Any, Dict, List, Optional

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agents.correlation_agent import run_correlation_agent
from app.agents.evidence_insight_agent import run_day2_review_agent, run_evidence_insight_agent
from app.agents.ingestion_agent import run_ingestion_agent
from app.agents.log_analysis_agent import run_log_analysis_agent
from app.agents.metric_intelligence_agent import run_metric_intelligence_agent
from app.agents.prediction_agent import run_prediction_agent
from app.agents.recommendation_agent import run_recommendation_agent
from app.agents.supervisor import run_supervisor_node
from app.db.session import get_session_factory
from app.llm.providers.base import BaseLLMProvider
from app.orchestration.state import AnalysisState
from app.services.observability.tracer import AgentTracer


def route_from_supervisor(state: AnalysisState) -> str | List[str]:
    """Conditional router mapping SupervisorDecision action + selected_agents into graph transitions."""
    decision = state.get("supervisor_decision") or {}
    action = decision.get("action")
    selected = list(decision.get("selected_agents") or [])

    if action == "run_ingestion":
        return "ingestion"
    if action == "dispatch_analysis_agents":
        branches = [a for a in selected if a in ("log_analysis", "metric_intelligence")]
        return branches if branches else "evidence_insight"
    if action == "dispatch_day2_correlation_prediction":
        branches = [a for a in selected if a in ("correlation", "prediction")]
        return branches if branches else "recommendation"
    if action == "run_correlation":
        return "correlation"
    if action == "run_prediction":
        return "prediction"
    if action == "run_recommendation":
        return "recommendation"
    if action == "run_day2_review":
        return "day2_review"
    if action == "reinvestigate":
        target = decision.get("target_reinvestigation_agent")
        if target in ("log_analysis", "metric_intelligence", "correlation", "prediction", "recommendation"):
            return target
        return "evidence_insight"
    if action == "run_evidence_review":
        return "evidence_insight"
    return END


def build_analysis_graph(provider: Optional[BaseLLMProvider] = None):
    """Compile the unified Day 1 + Day 2 Supervisor-Specialist LangGraph StateGraph."""
    session_factory = get_session_factory()

    def supervisor_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_supervisor_node(state, db=db, tracer=tracer, provider=provider)

    def ingestion_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_ingestion_agent(state, db=db, tracer=tracer, provider=provider)

    def log_analysis_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_log_analysis_agent(state, db=db, tracer=tracer, provider=provider)

    def metric_intelligence_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_metric_intelligence_agent(state, db=db, tracer=tracer, provider=provider)

    def correlation_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_correlation_agent(state, db=db, tracer=tracer, provider=provider)

    def prediction_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_prediction_agent(state, db=db, tracer=tracer, provider=provider)

    def recommendation_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_recommendation_agent(state, db=db, tracer=tracer, provider=provider)

    def supervisor_review_node(state: AnalysisState) -> Dict[str, Any]:
        # Fan-in synchronization barrier after parallel specialist execution
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            trace = tracer.start_agent_execution(
                agent_name="supervisor",
                task_type="fan_in_review",
                parent_task="parallel_specialists",
                input_summary={
                    "event_findings": len(state.get("event_findings") or []),
                    "metric_findings": len(state.get("metric_findings") or []),
                    "incidents": len(state.get("incident_groups") or []),
                    "predictions": len(state.get("predictions") or []),
                },
            )
            ev = tracer.finish_agent_execution(
                trace,
                status="completed",
                decision_summary=(
                    f"Synchronized specialist branches: {len(state.get('event_findings') or [])} event, "
                    f"{len(state.get('metric_findings') or [])} metric, "
                    f"{len(state.get('incident_groups') or [])} incident, "
                    f"{len(state.get('predictions') or [])} prediction items."
                ),
            )
            return {"agent_trace": [ev]}

    def evidence_insight_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_evidence_insight_agent(state, db=db, tracer=tracer, provider=provider)

    def day2_review_node(state: AnalysisState) -> Dict[str, Any]:
        with session_factory() as db:
            tracer = AgentTracer(db, state["analysis_run_id"])
            return run_day2_review_agent(state, db=db, tracer=tracer, provider=provider)

    builder = StateGraph(AnalysisState)
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("ingestion", ingestion_node)
    builder.add_node("log_analysis", log_analysis_node)
    builder.add_node("metric_intelligence", metric_intelligence_node)
    builder.add_node("supervisor_review", supervisor_review_node)
    builder.add_node("evidence_insight", evidence_insight_node)
    builder.add_node("correlation", correlation_node)
    builder.add_node("prediction", prediction_node)
    builder.add_node("recommendation", recommendation_node)
    builder.add_node("day2_review", day2_review_node)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "ingestion": "ingestion",
            "log_analysis": "log_analysis",
            "metric_intelligence": "metric_intelligence",
            "evidence_insight": "evidence_insight",
            "correlation": "correlation",
            "prediction": "prediction",
            "recommendation": "recommendation",
            "day2_review": "day2_review",
            END: END,
        },
    )
    builder.add_edge("ingestion", "supervisor")
    builder.add_edge("log_analysis", "supervisor_review")
    builder.add_edge("metric_intelligence", "supervisor_review")
    builder.add_edge("correlation", "supervisor_review")
    builder.add_edge("prediction", "supervisor_review")
    builder.add_edge("supervisor_review", "supervisor")
    builder.add_edge("evidence_insight", "supervisor")
    builder.add_edge("recommendation", "supervisor")
    builder.add_edge("day2_review", "supervisor")

    return builder.compile(checkpointer=MemorySaver())
