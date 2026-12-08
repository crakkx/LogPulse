"""ORM models for Day 1 Multi-Agent Analysis, Observability, Event Intelligence, Baselines, Detectors, and Findings."""
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, generate_uuid, utcnow


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    processing_job_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("processing_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    uploaded_file_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("uploaded_files.id", ondelete="SET NULL"), nullable=True, index=True
    )
    dataset: Mapped[str] = mapped_column(String(128), nullable=False, default="unknown", index=True)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    baseline_run_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="queued", index=True)
    current_phase: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    config: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    analysis_plan: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    schema_profile: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    artifact_paths: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    total_anomalies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verified_anomalies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unresolved_findings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tool_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    correlated_groups: Mapped[List["CorrelatedEventGroup"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    predictions: Mapped[List["IncidentPrediction"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    remediation_recommendations: Mapped[List["RemediationRecommendation"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    tasks: Mapped[List["AgentTask"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    traces: Mapped[List["AgentExecutionTrace"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    tool_calls: Mapped[List["AgentToolCall"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    anomalies: Mapped[List["AnomalyFinding"]] = relationship(
        back_populates="analysis_run", cascade="all, delete-orphan"
    )
    report: Mapped[Optional["Day1Report"]] = relationship(
        back_populates="analysis_run", uselist=False, cascade="all, delete-orphan"
    )


class AgentTask(Base):
    __tablename__ = "agent_tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    parallel_group: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    input_summary: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_summary: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="tasks")


class AgentExecutionTrace(Base):
    __tablename__ = "agent_execution_traces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_task_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("agent_tasks.id", ondelete="SET NULL"), nullable=True
    )
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    execution_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_task: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    parallel_group: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    routing_decision: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    decision_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    findings_produced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evidence_requested: Mapped[List[Any]] = mapped_column(JSONType, nullable=False, default=list)
    validation_result: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    retry_attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="traces")
    tool_calls: Mapped[List["AgentToolCall"]] = relationship(
        back_populates="trace", cascade="all, delete-orphan"
    )


class AgentToolCall(Base):
    __tablename__ = "agent_tool_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trace_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("agent_execution_traces.id", ondelete="CASCADE"), nullable=True, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    sanitized_args: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_summary: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="tool_calls")
    trace: Mapped[Optional["AgentExecutionTrace"]] = relationship(back_populates="tool_calls")


class EventTemplateRecord(Base):
    __tablename__ = "event_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    dataset: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_novel: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    semantic_novelty_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    first_seen_run_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class EventClassificationRecord(Base):
    __tablename__ = "event_classifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    cache_key: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    dataset: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    event_name: Mapped[str] = mapped_column(String(256), nullable=False)
    category: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    potential_impact: Mapped[str] = mapped_column(Text, nullable=False, default="")
    semantic_risk: Mapped[str] = mapped_column(String(32), nullable=False, default="low")
    is_possible_warning_signal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    classification_confidence: Mapped[str] = mapped_column(String(32), nullable=False, default="medium")
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FeatureDefinitionRecord(Base):
    __tablename__ = "feature_definitions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    feature_name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_field: Mapped[str] = mapped_column(String(128), nullable=False)
    aggregation: Mapped[str] = mapped_column(String(64), nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    selected_by: Mapped[str] = mapped_column(String(64), nullable=False, default="metric_intelligence")
    availability_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class BaselineVersionRecord(Base):
    __tablename__ = "baseline_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset: Mapped[str] = mapped_column(String(128), nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    reference_type: Mapped[str] = mapped_column(String(64), nullable=False, default="chronological_split")
    reference_period_start: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reference_period_end: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    window_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    feature_stats: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    event_distribution: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class DetectorModelRecord(Base):
    __tablename__ = "detector_models"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset: Mapped[str] = mapped_column(String(128), nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    detector_type: Mapped[str] = mapped_column(String(64), nullable=False, default="isolation_forest")
    model_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    feature_names: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    training_window_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    training_period: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class DetectorRunRecord(Base):
    __tablename__ = "detector_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    detector_type: Mapped[str] = mapped_column(String(64), nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    windows_evaluated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    anomalies_flagged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AnomalyFinding(Base):
    __tablename__ = "anomaly_findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    anomaly_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dataset: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    anomaly_type: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    affected_service: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    affected_component: Mapped[str] = mapped_column(String(256), nullable=False, default="(multiple)")
    window_start: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    window_end: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="medium", index=True)
    anomaly_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    detected_by: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    metrics: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    supporting_log_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    evidence_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    early_warning_signal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    validation_status: Mapped[str] = mapped_column(String(48), nullable=False, default="pending", index=True)
    limitations: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    raw_candidate: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="anomalies")
    evidences: Mapped[List["AnomalyEvidence"]] = relationship(
        back_populates="anomaly_finding", cascade="all, delete-orphan"
    )


class AnomalyEvidence(Base):
    __tablename__ = "anomaly_evidence"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    anomaly_finding_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("anomaly_findings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    log_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_file: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    line_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    timestamp: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    service: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    component: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    level: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    raw_log: Mapped[str] = mapped_column(Text, nullable=False)

    anomaly_finding: Mapped["AnomalyFinding"] = relationship(back_populates="evidences")


class ValidationResultRecord(Base):
    __tablename__ = "validation_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    anomaly_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    validation_status: Mapped[str] = mapped_column(String(48), nullable=False)
    verified_claims: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    unsupported_claims: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    requested_reinvestigation: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Day1Report(Base):
    __tablename__ = "day1_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    summary_json_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    summary_md_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary_payload: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="report")


class CorrelatedEventGroup(Base):
    __tablename__ = "correlated_event_groups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    group_label: Mapped[str] = mapped_column(String(256), nullable=False)
    affected_services: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    anomaly_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    window_start: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    window_end: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    correlation_type: Mapped[str] = mapped_column(String(64), nullable=False, default="temporal")
    event_timeline: Mapped[List[Dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    context_enrichment: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="correlated_groups")


class IncidentPrediction(Base):
    __tablename__ = "incident_predictions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    correlated_group_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("correlated_event_groups.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    affected_services: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    prediction_basis: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    time_to_failure_estimate: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    trend_direction: Mapped[str] = mapped_column(String(32), nullable=False, default="stable")
    evidence_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    supporting_anomaly_ids: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="predictions")
    recommendations: Mapped[List["RemediationRecommendation"]] = relationship(
        back_populates="prediction", cascade="all, delete-orphan"
    )


class RemediationRecommendation(Base):
    __tablename__ = "remediation_recommendations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    prediction_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("incident_predictions.id", ondelete="SET NULL"), nullable=True
    )
    action_title: Mapped[str] = mapped_column(String(512), nullable=False)
    action_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action_type: Mapped[str] = mapped_column(String(64), nullable=False, default="investigate")
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    target_service: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expected_impact: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    evidence_refs: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="remediation_recommendations")
    prediction: Mapped[Optional["IncidentPrediction"]] = relationship(back_populates="recommendations")
