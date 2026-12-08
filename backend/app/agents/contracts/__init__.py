"""Agent Pydantic contracts package."""
from app.agents.contracts.schemas import (
    AnalysisRunCreateRequest,
    AnalysisRunResponse,
    AnalysisScope,
    CandidateAnomaly,
    EventClassificationItem,
    EvidenceValidationVerdict,
    FeatureSelectionPlan,
    MetricDeviation,
    ReinvestigationTarget,
    SelectedFeatureSpec,
    SupervisorDecision,
    SUPERVISOR_ALLOWED_ACTIONS,
    TERMINAL_ANALYSIS_STATUSES,
)

__all__ = [
    "AnalysisRunCreateRequest",
    "AnalysisRunResponse",
    "AnalysisScope",
    "CandidateAnomaly",
    "EventClassificationItem",
    "EvidenceValidationVerdict",
    "FeatureSelectionPlan",
    "MetricDeviation",
    "ReinvestigationTarget",
    "SelectedFeatureSpec",
    "SupervisorDecision",
    "SUPERVISOR_ALLOWED_ACTIONS",
    "TERMINAL_ANALYSIS_STATUSES",
]
