"""Pydantic contracts for Supervisor decisions, specialist outputs, tool plans, and validation verdicts."""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SUPERVISOR_ALLOWED_ACTIONS = (
    "run_ingestion",
    "dispatch_analysis_agents",
    "run_evidence_review",
    "reinvestigate",
    "run_day2_pipeline",
    "finalize",
)
SPECIALIST_AGENT_NAMES = (
    "ingestion",
    "log_analysis",
    "metric_intelligence",
    "evidence_insight",
    "correlation_agent",
    "prediction_agent",
    "recommendation_agent",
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
        "reinvestigate",
        "run_day2_pipeline",
        "finalize",
    ]
    selected_agents: List[
        Literal[
            "ingestion",
            "log_analysis",
            "metric_intelligence",
            "evidence_insight",
            "correlation_agent",
            "prediction_agent",
            "recommendation_agent",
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
        Literal["log_analysis", "metric_intelligence"]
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
    run_id: Optional[str] = None
    baseline_run_id: Optional[str] = None
    window_seconds: List[int] = Field(default_factory=lambda: [30, 60])
    use_llm_classification: bool = True
    enable_isolation_forest: bool = True
    enable_sequence_analysis: bool = True
    max_reinvestigations: int = Field(default=2, ge=0, le=5)


class AnalysisRunResponse(BaseModel):
    id: str
    processing_job_id: Optional[str] = None
    uploaded_file_id: Optional[str] = None
    dataset: str
    run_id: str
    baseline_run_id: Optional[str] = None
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
    tool_call_count: int
    llm_call_count: int
    error_message: Optional[str] = None
    cancel_requested: bool
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None
