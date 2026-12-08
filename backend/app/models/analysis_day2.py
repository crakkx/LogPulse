"""ORM models for Day 2 Correlation, Prediction, Recommendations, Conversational Advisor, and Unified Reports."""
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, generate_uuid, utcnow

if TYPE_CHECKING:
    from app.models.analysis import AnalysisRun


class IncidentRecord(Base):
    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    incident_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dataset: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    incident_type: Mapped[str] = mapped_column(String(128), nullable=False, default="correlated_incident")
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="open")
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="medium", index=True)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    confidence_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    affected_services: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    affected_components: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    start_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    end_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    context_enrichment: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    possible_initiating_event: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    possible_propagation_sequence: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    alternative_explanations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    missing_context: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    evidence_refs: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    graph_payload: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    validation_status: Mapped[str] = mapped_column(String(48), nullable=False, default="pending", index=True)
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="incidents")
    anomaly_links: Mapped[List["IncidentAnomalyLink"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )
    relationships: Mapped[List["CorrelationRelationshipRecord"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )
    timeline_events: Mapped[List["IncidentTimelineEventRecord"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )


class IncidentAnomalyLink(Base):
    __tablename__ = "incident_anomalies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    incident_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    anomaly_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="correlated_signal")

    incident: Mapped["IncidentRecord"] = relationship(back_populates="anomaly_links")


class CorrelationRelationshipRecord(Base):
    __tablename__ = "correlation_relationships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    incident_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_node: Mapped[str] = mapped_column(String(256), nullable=False)
    target_node: Mapped[str] = mapped_column(String(256), nullable=False)
    source_type: Mapped[str] = mapped_column(String(48), nullable=False, default="log_event")
    target_type: Mapped[str] = mapped_column(String(48), nullable=False, default="log_event")
    relationship_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    evidence_status: Mapped[str] = mapped_column(String(32), nullable=False, default="observed")
    relationship_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    time_delta_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    evidence_refs: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")

    incident: Mapped["IncidentRecord"] = relationship(back_populates="relationships")


class IncidentTimelineEventRecord(Base):
    __tablename__ = "incident_timeline_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    incident_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    log_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    anomaly_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    service: Mapped[str] = mapped_column(String(128), nullable=False, default="unknown")
    component: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    level: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    event_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    resource_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    evidence_status: Mapped[str] = mapped_column(String(32), nullable=False, default="observed")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_log_excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")

    incident: Mapped["IncidentRecord"] = relationship(back_populates="timeline_events")


class PredictionRunRecord(Base):
    __tablename__ = "prediction_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cutoff_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    horizon_minutes: Mapped[List[int]] = mapped_column(JSONType, nullable=False, default=list)
    selected_model: Mapped[str] = mapped_column(String(64), nullable=False, default="abstained")
    data_sufficiency_status: Mapped[str] = mapped_column(String(64), nullable=False, default="sufficient")
    backtest_summary: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    supervised_status: Mapped[str] = mapped_column(String(64), nullable=False, default="skipped")
    supervised_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PredictionRecord(Base):
    __tablename__ = "predictions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    prediction_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    prediction_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    cutoff_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    affected_service: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    prediction_type: Mapped[str] = mapped_column(String(64), nullable=False)
    predicted_issue: Mapped[str] = mapped_column(String(512), nullable=False)
    forecast_horizon_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    risk_level: Mapped[str] = mapped_column(String(32), nullable=False, default="low", index=True)
    risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    score_type: Mapped[str] = mapped_column(String(48), nullable=False, default="heuristic_risk")
    forecast_metrics: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    precursor_signals: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    supporting_anomaly_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    supporting_log_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    model_used: Mapped[str] = mapped_column(String(64), nullable=False, default="ewma_trend")
    confidence_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    validation_status: Mapped[str] = mapped_column(String(48), nullable=False, default="pending", index=True)
    replay_actual_outcome: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="predictions")
    forecasts: Mapped[List["MetricForecastRecord"]] = relationship(
        back_populates="prediction", cascade="all, delete-orphan"
    )


class MetricForecastRecord(Base):
    __tablename__ = "metric_forecasts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    prediction_record_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("predictions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    history_points: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    forecast_points: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    threshold_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    predicted_breach_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    backtest_mae: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    backtest_rmse: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    prediction: Mapped["PredictionRecord"] = relationship(back_populates="forecasts")


class RiskAssessmentRecord(Base):
    __tablename__ = "risk_assessments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    cutoff_timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    score_type: Mapped[str] = mapped_column(String(48), nullable=False, default="heuristic_risk")
    composite_risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_level: Mapped[str] = mapped_column(String(32), nullable=False, default="low")
    component_scores: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    abstained: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    abstain_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RecommendationRecord(Base):
    __tablename__ = "recommendations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recommendation_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    incident_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    prediction_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    anomaly_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    priority: Mapped[str] = mapped_column(String(32), nullable=False, default="medium", index=True)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False, default="diagnostic")
    action: Mapped[str] = mapped_column(Text, nullable=False)
    justification: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expected_impact: Mapped[str] = mapped_column(Text, nullable=False, default="unknown")
    preconditions: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    verification_steps: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    possible_risks: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    requires_human_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    supporting_log_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    supporting_prediction_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    knowledge_source: Mapped[str] = mapped_column(String(128), nullable=False, default="generic_troubleshooting_playbook")
    confidence_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    validation_status: Mapped[str] = mapped_column(String(48), nullable=False, default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="recommendations")


class RecommendationValidationRecord(Base):
    __tablename__ = "recommendation_validations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    finding_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    finding_type: Mapped[str] = mapped_column(String(32), nullable=False, default="recommendation", index=True)
    status: Mapped[str] = mapped_column(String(48), nullable=False)
    verified_claims: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    unsupported_claims: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    validation_errors: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    target_agent: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reinvestigation_task: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_required: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AdvisorSessionRecord(Base):
    __tablename__ = "advisor_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="Operational Advisor Session")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    messages: Mapped[List["AdvisorMessageRecord"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="AdvisorMessageRecord.created_at"
    )


class AdvisorMessageRecord(Base):
    __tablename__ = "advisor_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("advisor_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(24), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    cited_evidence: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    unavailable_info: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    needs_clarification: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    llm_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    session: Mapped["AdvisorSessionRecord"] = relationship(back_populates="messages")
    tool_calls: Mapped[List["AdvisorToolCallRecord"]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class AdvisorToolCallRecord(Base):
    __tablename__ = "advisor_tool_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("advisor_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("advisor_messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    sanitized_args: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_summary: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    message: Mapped["AdvisorMessageRecord"] = relationship(back_populates="tool_calls")


class FinalReportRecord(Base):
    __tablename__ = "final_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    summary_json_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    summary_md_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary_payload: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="final_report")
