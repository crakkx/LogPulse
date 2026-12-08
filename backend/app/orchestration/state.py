"""Typed LangGraph AnalysisState / InvestigationState definition with parallel-safe reducers."""
from typing import Annotated, Any, Dict, List, TypedDict

from app.orchestration.reducers import (
    append_list,
    merge_dicts,
    merge_findings,
    merge_incidents,
    merge_list_dedup,
    merge_predictions,
    merge_recommendations,
    sum_ints,
)


class AnalysisState(TypedDict, total=False):
    analysis_run_id: str
    source_analysis_run_id: str
    job_id: str
    uploaded_file_id: str
    dataset_id: str
    run_id: str
    baseline_run_id: str
    investigation_mode: str
    cutoff_timestamp: str

    input_file_ref: str
    parsed_artifact_ref: str
    dataset_profile_ref: str
    enriched_logs_ref: str
    window_features_ref: str
    baselines_ref: str
    templates_ref: str
    classifications_ref: str
    embeddings_ref: str
    day1_findings_ref: str

    config: Dict[str, Any]
    schema_profile: Dict[str, Any]
    analysis_plan: Dict[str, Any]
    supervisor_decision: Dict[str, Any]

    ingestion_result: Dict[str, Any]
    event_findings: Annotated[List[Dict[str, Any]], merge_findings]
    metric_findings: Annotated[List[Dict[str, Any]], merge_findings]
    event_summary: Dict[str, Any]
    metric_summary: Dict[str, Any]
    limitations: Annotated[List[str], merge_list_dedup]
    skipped_methods: Annotated[List[Dict[str, str]], append_list]

    anomaly_candidates: List[Dict[str, Any]]
    verified_anomalies: List[Dict[str, Any]]
    unresolved_findings: List[Dict[str, Any]]

    # Day 2 State (Correlation, Prediction, Recommendation, Review)
    incident_groups: Annotated[List[Dict[str, Any]], merge_incidents]
    correlation_graph_refs: Annotated[List[str], merge_list_dedup]
    correlation_summary: Dict[str, Any]
    predictions: Annotated[List[Dict[str, Any]], merge_predictions]
    risk_assessments: List[Dict[str, Any]]
    prediction_summary: Dict[str, Any]
    recommendations: Annotated[List[Dict[str, Any]], merge_recommendations]
    recommendation_summary: Dict[str, Any]

    evidence_refs: Annotated[List[Dict[str, Any]], append_list]
    validation_results: Annotated[List[Dict[str, Any]], append_list]
    day2_validation_results: Annotated[List[Dict[str, Any]], append_list]
    reinvestigation_requests: List[Dict[str, Any]]
    _needs_revalidation: bool
    _needs_day2_revalidation: bool

    pending_tasks: List[str]
    completed_tasks: Annotated[List[str], merge_list_dedup]
    dispatched_branches: List[str]

    agent_trace: Annotated[List[Dict[str, Any]], append_list]
    retry_counts: Annotated[Dict[str, int], merge_dicts]
    iteration_count: int
    tool_call_count: Annotated[int, sum_ints]
    llm_call_count: Annotated[int, sum_ints]

    final_report: Dict[str, Any]
    artifact_paths: Annotated[Dict[str, str], merge_dicts]
    status: str
    error_message: str


InvestigationState = AnalysisState
