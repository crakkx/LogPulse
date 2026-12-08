"""Multi-agent Day 1 observability, event intelligence, baselines, detectors, and anomalies tables.

Revision ID: 0002_multi_agent_day1
Revises: 0001_initial_schema
Create Date: 2026-12-07 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db.base import JSONType

revision: str = "0002_multi_agent_day1"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("processing_job_id", sa.String(length=36), nullable=True),
        sa.Column("uploaded_file_id", sa.String(length=36), nullable=True),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("baseline_run_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=48), nullable=False),
        sa.Column("current_phase", sa.String(length=64), nullable=False),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("config", JSONType, nullable=False),
        sa.Column("analysis_plan", JSONType, nullable=False),
        sa.Column("schema_profile", JSONType, nullable=False),
        sa.Column("artifact_paths", JSONType, nullable=False),
        sa.Column("total_anomalies", sa.Integer(), nullable=False),
        sa.Column("verified_anomalies", sa.Integer(), nullable=False),
        sa.Column("unresolved_findings", sa.Integer(), nullable=False),
        sa.Column("tool_call_count", sa.Integer(), nullable=False),
        sa.Column("llm_call_count", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["uploaded_file_id"], ["uploaded_files.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_analysis_runs_created_at", "analysis_runs", ["created_at"])
    op.create_index("ix_analysis_runs_dataset", "analysis_runs", ["dataset"])
    op.create_index("ix_analysis_runs_processing_job_id", "analysis_runs", ["processing_job_id"])
    op.create_index("ix_analysis_runs_run_id", "analysis_runs", ["run_id"])
    op.create_index("ix_analysis_runs_status", "analysis_runs", ["status"])

    op.create_table(
        "agent_tasks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("task_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("parallel_group", sa.String(length=64), nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("input_summary", JSONType, nullable=False),
        sa.Column("output_summary", JSONType, nullable=False),
        sa.Column("findings_count", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_tasks_agent_name", "agent_tasks", ["agent_name"])
    op.create_index("ix_agent_tasks_analysis_run_id", "agent_tasks", ["analysis_run_id"])

    op.create_table(
        "agent_execution_traces",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("agent_task_id", sa.String(length=36), nullable=True),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("parent_task", sa.String(length=64), nullable=True),
        sa.Column("parallel_group", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("routing_decision", JSONType, nullable=False),
        sa.Column("decision_summary", sa.Text(), nullable=False),
        sa.Column("findings_produced", sa.Integer(), nullable=False),
        sa.Column("evidence_requested", JSONType, nullable=False),
        sa.Column("validation_result", JSONType, nullable=False),
        sa.Column("retry_attempt", sa.Integer(), nullable=False),
        sa.Column("llm_model", sa.String(length=128), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["agent_task_id"], ["agent_tasks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_execution_traces_agent_name", "agent_execution_traces", ["agent_name"])
    op.create_index("ix_agent_execution_traces_analysis_run_id", "agent_execution_traces", ["analysis_run_id"])

    op.create_table(
        "agent_tool_calls",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("trace_id", sa.String(length=36), nullable=True),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("sanitized_args", JSONType, nullable=False),
        sa.Column("output_summary", JSONType, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["trace_id"], ["agent_execution_traces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_tool_calls_agent_name", "agent_tool_calls", ["agent_name"])
    op.create_index("ix_agent_tool_calls_analysis_run_id", "agent_tool_calls", ["analysis_run_id"])
    op.create_index("ix_agent_tool_calls_tool_name", "agent_tool_calls", ["tool_name"])
    op.create_index("ix_agent_tool_calls_trace_id", "agent_tool_calls", ["trace_id"])

    op.create_table(
        "event_templates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=True),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("template_text", sa.Text(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("is_novel", sa.Boolean(), nullable=False),
        sa.Column("semantic_novelty_score", sa.Float(), nullable=False),
        sa.Column("first_seen_run_id", sa.String(length=128), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_templates_analysis_run_id", "event_templates", ["analysis_run_id"])
    op.create_index("ix_event_templates_dataset", "event_templates", ["dataset"])
    op.create_index("ix_event_templates_event_id", "event_templates", ["event_id"])

    op.create_table(
        "event_classifications",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("template_text", sa.Text(), nullable=False),
        sa.Column("event_name", sa.String(length=256), nullable=False),
        sa.Column("category", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("potential_impact", sa.Text(), nullable=False),
        sa.Column("semantic_risk", sa.String(length=32), nullable=False),
        sa.Column("is_possible_warning_signal", sa.Boolean(), nullable=False),
        sa.Column("classification_confidence", sa.String(length=32), nullable=False),
        sa.Column("model_version", sa.String(length=128), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cache_key"),
    )
    op.create_index("ix_event_classifications_cache_key", "event_classifications", ["cache_key"])
    op.create_index("ix_event_classifications_dataset", "event_classifications", ["dataset"])

    op.create_table(
        "feature_definitions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("feature_name", sa.String(length=128), nullable=False),
        sa.Column("source_field", sa.String(length=128), nullable=False),
        sa.Column("aggregation", sa.String(length=64), nullable=False),
        sa.Column("unit", sa.String(length=64), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("selected_by", sa.String(length=64), nullable=False),
        sa.Column("availability_pct", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_feature_definitions_analysis_run_id", "feature_definitions", ["analysis_run_id"])

    op.create_table(
        "baseline_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("reference_type", sa.String(length=64), nullable=False),
        sa.Column("reference_period_start", sa.String(length=64), nullable=True),
        sa.Column("reference_period_end", sa.String(length=64), nullable=True),
        sa.Column("window_count", sa.Integer(), nullable=False),
        sa.Column("feature_stats", JSONType, nullable=False),
        sa.Column("event_distribution", JSONType, nullable=False),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_baseline_versions_analysis_run_id", "baseline_versions", ["analysis_run_id"])

    op.create_table(
        "detector_models",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("detector_type", sa.String(length=64), nullable=False),
        sa.Column("model_path", sa.String(length=1024), nullable=False),
        sa.Column("feature_names", JSONType, nullable=False),
        sa.Column("training_window_count", sa.Integer(), nullable=False),
        sa.Column("random_seed", sa.Integer(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("training_period", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_detector_models_analysis_run_id", "detector_models", ["analysis_run_id"])

    op.create_table(
        "detector_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("detector_type", sa.String(length=64), nullable=False),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("windows_evaluated", sa.Integer(), nullable=False),
        sa.Column("anomalies_flagged", sa.Integer(), nullable=False),
        sa.Column("summary", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_detector_runs_analysis_run_id", "detector_runs", ["analysis_run_id"])

    op.create_table(
        "anomaly_findings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("anomaly_id", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("anomaly_type", sa.String(length=128), nullable=False),
        sa.Column("affected_service", sa.String(length=128), nullable=False),
        sa.Column("affected_component", sa.String(length=256), nullable=False),
        sa.Column("window_start", sa.String(length=64), nullable=True),
        sa.Column("window_end", sa.String(length=64), nullable=True),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("anomaly_score", sa.Float(), nullable=False),
        sa.Column("detected_by", JSONType, nullable=False),
        sa.Column("metrics", JSONType, nullable=False),
        sa.Column("supporting_log_ids", JSONType, nullable=False),
        sa.Column("evidence_summary", sa.Text(), nullable=False),
        sa.Column("early_warning_signal", sa.Boolean(), nullable=False),
        sa.Column("validation_status", sa.String(length=48), nullable=False),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("raw_candidate", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_anomaly_findings_affected_service", "anomaly_findings", ["affected_service"])
    op.create_index("ix_anomaly_findings_analysis_run_id", "anomaly_findings", ["analysis_run_id"])
    op.create_index("ix_anomaly_findings_anomaly_id", "anomaly_findings", ["anomaly_id"])
    op.create_index("ix_anomaly_findings_anomaly_type", "anomaly_findings", ["anomaly_type"])
    op.create_index("ix_anomaly_findings_severity", "anomaly_findings", ["severity"])
    op.create_index("ix_anomaly_findings_validation_status", "anomaly_findings", ["validation_status"])

    op.create_table(
        "anomaly_evidence",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("anomaly_finding_id", sa.String(length=36), nullable=False),
        sa.Column("log_id", sa.String(length=64), nullable=False),
        sa.Column("source_file", sa.String(length=255), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.String(length=64), nullable=True),
        sa.Column("service", sa.String(length=128), nullable=True),
        sa.Column("component", sa.String(length=256), nullable=True),
        sa.Column("level", sa.String(length=32), nullable=True),
        sa.Column("raw_log", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["anomaly_finding_id"], ["anomaly_findings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_anomaly_evidence_anomaly_finding_id", "anomaly_evidence", ["anomaly_finding_id"])
    op.create_index("ix_anomaly_evidence_log_id", "anomaly_evidence", ["log_id"])

    op.create_table(
        "validation_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("anomaly_id", sa.String(length=64), nullable=False),
        sa.Column("validation_status", sa.String(length=48), nullable=False),
        sa.Column("verified_claims", JSONType, nullable=False),
        sa.Column("unsupported_claims", JSONType, nullable=False),
        sa.Column("requested_reinvestigation", JSONType, nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_validation_results_analysis_run_id", "validation_results", ["analysis_run_id"])
    op.create_index("ix_validation_results_anomaly_id", "validation_results", ["anomaly_id"])

    op.create_table(
        "day1_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("summary_json_path", sa.String(length=1024), nullable=False),
        sa.Column("summary_md_path", sa.String(length=1024), nullable=False),
        sa.Column("executive_summary", sa.Text(), nullable=False),
        sa.Column("summary_payload", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("analysis_run_id"),
    )


def downgrade() -> None:
    op.drop_table("day1_reports")
    op.drop_table("validation_results")
    op.drop_table("anomaly_evidence")
    op.drop_table("anomaly_findings")
    op.drop_table("detector_runs")
    op.drop_table("detector_models")
    op.drop_table("baseline_versions")
    op.drop_table("feature_definitions")
    op.drop_table("event_classifications")
    op.drop_table("event_templates")
    op.drop_table("agent_tool_calls")
    op.drop_table("agent_execution_traces")
    op.drop_table("agent_tasks")
    op.drop_table("analysis_runs")
