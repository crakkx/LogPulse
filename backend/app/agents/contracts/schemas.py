"""Pydantic contracts for Supervisor decisions, specialist outputs, tool plans, and validation verdicts."""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SUPERVISOR_ALLOWED_ACTIONS = (
    "run_ingestion",
    "dispatch_analysis_agents",
    "run_evidence_review",
    "dispatch_day2_correlation_prediction",
    "run_correlation",
    "run_prediction",
    "run_recommendation",
    "run_day2_review",
    "reinvestigate",
    "finalize",
)
SPECIALIST_AGENT_NAMES = (
    "ingestion",
    "log_analysis",
    "metric_intelligence",
    "evidence_insight",
    "correlation",
    "prediction",
    "recommendation",
    "advisor",
)
TERMINAL_ANALYSIS_STATUSES = (
    "completed",
    "completed_with_limitations",
    "requires_review",
    "failed",
    "cancelled",
)


class AnalysisScope(BaseModel):
    services: List[str] = Field(default_factory=list)
    window_candidates_seconds: List[int] = Field(default_factory=lambda: [30, 60])
    metrics: List[str] = Field(default_factory=list)
    focus_anomalies: List[str] = Field(default_factory=list)


class SupervisorDecision(BaseModel):
    action: Literal[
        "run_ingestion",
        "dispatch_analysis_agents",
        "run_evidence_review",
        "dispatch_day2_correlation_prediction",
        "run_correlation",
        "run_prediction",
        "run_recommendation",
        "run_day2_review",
        "reinvestigate",
        "finalize",
    ]
    selected_agents: List[
        Literal[
            "ingestion",
            "log_analysis",
            "metric_intelligence",
            "evidence_insight",
            "correlation",
            "prediction",
            "recommendation",
        ]
    ] = Field(default_factory=list)
    decision_summary: str = Field(min_length=3, max_length=1000)
    analysis_scope: AnalysisScope = Field(default_factory=AnalysisScope)
    missing_evidence: List[str] = Field(default_factory=list)
    status: Literal[
        "continue",
        "completed",
        "completed_with_limitations",
        "requires_review",
        "failed",
        "cancelled",
    ] = "continue"
    target_reinvestigation_agent: Optional[
        Literal[
            "log_analysis",
            "metric_intelligence",
            "correlation",
            "prediction",
            "recommendation",
        ]
    ] = None
    reinvestigation_task: Optional[str] = None


class EventClassificationItem(BaseModel):
    event_id: str
    event_name: str = Field(min_length=2, max_length=256)
    category: str = Field(min_length=2, max_length=128)
    event_type: Literal["normal", "warning", "failure", "resource", "security", "unknown"] = "unknown"
    description: str = Field(default="")
    potential_impact: str = Field(default="")
    semantic_risk: Literal["low", "medium", "high", "critical", "unknown"] = "low"
    is_possible_warning_signal: bool = False
    classification_confidence: Literal["low", "medium", "high"] = "medium"


class SelectedFeatureSpec(BaseModel):
    feature_name: str
    source_field: str
    aggregation: Literal["count", "rate", "mean", "median", "p95", "max", "min", "std", "rate_of_change"]
    unit: Optional[str] = None
    rationale: str


class FeatureSelectionPlan(BaseModel):
    selected_features: List[SelectedFeatureSpec] = Field(default_factory=list)
    window_seconds: List[int] = Field(default_factory=lambda: [30, 60])
    detectors_to_run: List[Literal["statistical", "isolation_forest", "trends"]] = Field(
        default_factory=lambda: ["statistical", "isolation_forest", "trends"]
    )
    excluded_fields: Dict[str, str] = Field(default_factory=dict)
    reasoning_summary: str = ""


class MetricDeviation(BaseModel):
    name: str
    baseline: Optional[float] = None
    observed: Optional[float] = None
    unit: Optional[str] = None
    observation_count: int = 0
    deviation_percent: Optional[float] = None


class CandidateAnomaly(BaseModel):
    anomaly_id: str
    dataset: str
    run_id: str
    title: str
    anomaly_type: str
    affected_service: str
    affected_component: str = "(multiple)"
    window_start: Optional[str] = None
    window_end: Optional[str] = None
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    anomaly_score: float = Field(ge=0.0, le=100.0)
    detected_by: List[str] = Field(default_factory=list)
    metrics: List[MetricDeviation] = Field(default_factory=list)
    supporting_log_ids: List[str] = Field(default_factory=list)
    evidence_summary: str = ""
    early_warning_signal: bool = True
    validation_status: Literal["pending", "verified", "insufficient_evidence", "unverified"] = "pending"
    limitations: List[str] = Field(default_factory=list)
    source_agent: str = ""
    detector_scores: Dict[str, float] = Field(default_factory=dict)


class ReinvestigationTarget(BaseModel):
    target_agent: Literal["log_analysis", "metric_intelligence"]
    task: str


class EvidenceValidationVerdict(BaseModel):
    anomaly_id: str
    validation_status: Literal["verified", "insufficient_evidence", "unverified"]
    verified_claims: List[str] = Field(default_factory=list)
    unsupported_claims: List[str] = Field(default_factory=list)
    requested_reinvestigation: Optional[ReinvestigationTarget] = None


class AnalysisRunCreateRequest(BaseModel):
    processing_job_id: Optional[str] = None
    uploaded_file_id: Optional[str] = None
    source_analysis_run_id: Optional[str] = None
    run_id: Optional[str] = None
    baseline_run_id: Optional[str] = None
    investigation_mode: Literal["day1", "day2", "replay"] = "day1"
    enable_day2: bool = False
    cutoff_timestamp: Optional[str] = None
    forecast_horizons_minutes: List[int] = Field(default_factory=lambda: [1, 5, 10, 15])
    window_seconds: List[int] = Field(default_factory=lambda: [30, 60])
    use_llm_classification: bool = True
    enable_isolation_forest: bool = True
    enable_sequence_analysis: bool = True
    max_reinvestigations: int = Field(default=2, ge=0, le=5)


class InvestigationCreateRequest(AnalysisRunCreateRequest):
    investigation_mode: Literal["day1", "day2", "replay"] = "day2"
    enable_day2: bool = True


class AnalysisRunResponse(BaseModel):
    id: str
    processing_job_id: Optional[str] = None
    uploaded_file_id: Optional[str] = None
    source_analysis_run_id: Optional[str] = None
    dataset: str
    run_id: str
    baseline_run_id: Optional[str] = None
    investigation_mode: str = "day1"
    cutoff_timestamp: Optional[str] = None
    status: str
    current_phase: str
    progress: float
    config: Dict[str, Any] = Field(default_factory=dict)
    analysis_plan: Dict[str, Any] = Field(default_factory=dict)
    schema_profile: Dict[str, Any] = Field(default_factory=dict)
    artifact_paths: Dict[str, Any] = Field(default_factory=dict)
    total_anomalies: int
    verified_anomalies: int
    unresolved_findings: int
    correlated_incidents: int = 0
    predicted_risks: int = 0
    recommendations_count: int = 0
    tool_call_count: int
    llm_call_count: int
    error_message: Optional[str] = None
    cancel_requested: bool
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None


# ==================== Day 2 Contracts ====================


class CorrelationRelationship(BaseModel):
    source_node: str
    target_node: str
    source_type: str = "log_event"
    target_type: str = "log_event"
    relationship_type: Literal[
        "same_request",
        "same_resource",
        "temporal_proximity",
        "semantic_similarity",
        "observed_dependency",
        "inferred_dependency",
        "possible_propagation",
    ]
    evidence_status: Literal["observed", "inferred"] = "observed"
    relationship_score: float = Field(ge=0.0, le=1.0)
    time_delta_seconds: Optional[float] = None
    evidence_refs: List[str] = Field(default_factory=list)
    explanation: str = ""


class TimelineEvent(BaseModel):
    sequence_index: int
    timestamp: Optional[str] = None
    log_id: Optional[str] = None
    anomaly_id: Optional[str] = None
    service: str = "unknown"
    component: Optional[str] = None
    level: Optional[str] = None
    event_id: Optional[str] = None
    request_id: Optional[str] = None
    resource_ids: List[str] = Field(default_factory=list)
    evidence_status: Literal["observed", "inferred"] = "observed"
    summary: str = ""
    raw_log_excerpt: str = ""


class CorrelatedIncident(BaseModel):
    incident_id: str
    dataset: str
    run_id: str
    title: str
    incident_type: str = "correlated_incident"
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_rationale: str = ""
    related_anomaly_ids: List[str] = Field(default_factory=list)
    affected_services: List[str] = Field(default_factory=list)
    affected_components: List[str] = Field(default_factory=list)
    start_timestamp: Optional[str] = None
    end_timestamp: Optional[str] = None
    context_enrichment: Dict[str, Any] = Field(default_factory=dict)
    event_timeline: List[TimelineEvent] = Field(default_factory=list)
    relationship_graph: Dict[str, Any] = Field(default_factory=dict)
    relationships: List[CorrelationRelationship] = Field(default_factory=list)
    evidence_references: List[str] = Field(default_factory=list)
    possible_initiating_event: Dict[str, Any] = Field(default_factory=dict)
    possible_propagation_sequence: List[Dict[str, Any]] = Field(default_factory=list)
    alternative_explanations: List[str] = Field(default_factory=list)
    missing_context: List[str] = Field(default_factory=list)
    validation_status: Literal["pending", "verified", "insufficient_evidence", "unverified", "requires_reinvestigation"] = "pending"
    limitations: List[str] = Field(default_factory=list)


class ForecastPoint(BaseModel):
    timestamp: str
    horizon_minutes: int
    value: float
    lower: Optional[float] = None
    upper: Optional[float] = None
    threshold: Optional[float] = None
    breaches_threshold: bool = False


class MetricForecastSpec(BaseModel):
    service: str
    metric_name: str
    model_name: str
    window_seconds: int
    current_value: Optional[float] = None
    threshold_value: Optional[float] = None
    predicted_breach_timestamp: Optional[str] = None
    trend_slope: Optional[float] = None
    backtest_mae: Optional[float] = None
    backtest_rmse: Optional[float] = None
    history_points: List[Dict[str, Any]] = Field(default_factory=list)
    forecast_points: List[ForecastPoint] = Field(default_factory=list)


class PrecursorSignal(BaseModel):
    signal_type: str
    service: str
    description: str
    observed_count: int = 0
    recent_delta: Optional[float] = None
    supporting_log_ids: List[str] = Field(default_factory=list)


class PredictionItem(BaseModel):
    prediction_id: str
    prediction_timestamp: str
    cutoff_timestamp: Optional[str] = None
    affected_service: str
    prediction_type: Literal[
        "forecast_threshold_breach",
        "emerging_risk",
        "ongoing_incident_excluded",
        "abstained",
    ]
    predicted_issue: str
    forecast_horizon_minutes: int = 5
    risk_level: Literal["low", "medium", "high", "abstained"] = "low"
    risk_score: float = Field(ge=0.0, le=100.0)
    score_type: Literal["heuristic_risk"] = "heuristic_risk"
    forecast_metrics: List[MetricForecastSpec] = Field(default_factory=list)
    precursor_signals: List[PrecursorSignal] = Field(default_factory=list)
    supporting_anomaly_ids: List[str] = Field(default_factory=list)
    supporting_log_ids: List[str] = Field(default_factory=list)
    model_used: str = "ewma_trend"
    confidence_rationale: str = ""
    limitations: List[str] = Field(default_factory=list)
    validation_status: Literal["pending", "verified", "insufficient_evidence", "unverified", "requires_reinvestigation"] = "pending"


class RecommendationItem(BaseModel):
    recommendation_id: str
    incident_id: Optional[str] = None
    prediction_id: Optional[str] = None
    anomaly_id: Optional[str] = None
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    action_type: Literal["diagnostic", "mitigation"] = "diagnostic"
    action: str
    justification: str = ""
    expected_impact: str = "unknown"
    preconditions: List[str] = Field(default_factory=list)
    verification_steps: List[str] = Field(default_factory=list)
    possible_risks: List[str] = Field(default_factory=list)
    requires_human_approval: bool = False
    supporting_log_ids: List[str] = Field(default_factory=list)
    supporting_prediction_ids: List[str] = Field(default_factory=list)
    knowledge_source: str = "generic_troubleshooting_playbook"
    confidence_rationale: str = ""
    limitations: List[str] = Field(default_factory=list)
    validation_status: Literal["pending", "verified", "insufficient_evidence", "unverified", "requires_reinvestigation"] = "pending"


class Day2ValidationVerdict(BaseModel):
    finding_id: str
    finding_type: Literal["correlation", "prediction", "recommendation"]
    status: Literal["verified", "requires_reinvestigation", "unverified"]
    verified_claims: List[str] = Field(default_factory=list)
    unsupported_claims: List[str] = Field(default_factory=list)
    validation_errors: List[str] = Field(default_factory=list)
    target_agent: Optional[Literal["correlation", "prediction", "recommendation"]] = None
    reinvestigation_task: Optional[str] = None
    evidence_required: List[str] = Field(default_factory=list)


class AdvisorSessionCreateRequest(BaseModel):
    analysis_run_id: str
    title: Optional[str] = None


class AdvisorMessageCreateRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


class AdvisorToolCallItem(BaseModel):
    tool_name: str
    sanitized_args: Dict[str, Any] = Field(default_factory=dict)
    output_summary: Dict[str, Any] = Field(default_factory=dict)
    status: str = "success"
    latency_ms: float = 0.0


class AdvisorMessageResponse(BaseModel):
    id: str
    session_id: str
    analysis_run_id: str
    role: str
    content: str
    cited_evidence: Dict[str, Any] = Field(default_factory=dict)
    unavailable_info: List[str] = Field(default_factory=list)
    needs_clarification: bool = False
    llm_model: Optional[str] = None
    total_tokens: Optional[int] = None
    latency_ms: float = 0.0
    tool_calls: List[AdvisorToolCallItem] = Field(default_factory=list)
    created_at: datetime


class AdvisorSessionResponse(BaseModel):
    id: str
    analysis_run_id: str
    dataset: str
    title: str
    created_at: datetime
    updated_at: datetime
    messages: List[AdvisorMessageResponse] = Field(default_factory=list)
