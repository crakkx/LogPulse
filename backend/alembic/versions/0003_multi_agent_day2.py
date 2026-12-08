"""Multi-agent Day 2 correlation, prediction, recommendation, advisor, and final report tables.

Revision ID: 0003_multi_agent_day2
Revises: 0002_multi_agent_day1
Create Date: 2026-12-08 12:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db.base import JSONType

revision: str = "0003_multi_agent_day2"
down_revision: Union[str, Sequence[str], None] = "0002_multi_agent_day1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("analysis_runs", sa.Column("source_analysis_run_id", sa.String(length=36), nullable=True))
    op.add_column(
        "analysis_runs",
        sa.Column("investigation_mode", sa.String(length=32), nullable=False, server_default="day1"),
    )
    op.add_column("analysis_runs", sa.Column("cutoff_timestamp", sa.String(length=64), nullable=True))
    op.add_column(
        "analysis_runs",
        sa.Column("correlated_incidents", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "analysis_runs",
        sa.Column("predicted_risks", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "analysis_runs",
        sa.Column("recommendations_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_analysis_runs_source_analysis_run_id", "analysis_runs", ["source_analysis_run_id"])

    op.create_table(
        "incidents",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("incident_id", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("incident_type", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("confidence_rationale", sa.Text(), nullable=False),
        sa.Column("affected_services", JSONType, nullable=False),
        sa.Column("affected_components", JSONType, nullable=False),
        sa.Column("start_timestamp", sa.String(length=64), nullable=True),
        sa.Column("end_timestamp", sa.String(length=64), nullable=True),
        sa.Column("context_enrichment", JSONType, nullable=False),
        sa.Column("possible_initiating_event", JSONType, nullable=False),
        sa.Column("possible_propagation_sequence", JSONType, nullable=False),
        sa.Column("alternative_explanations", JSONType, nullable=False),
        sa.Column("missing_context", JSONType, nullable=False),
        sa.Column("evidence_refs", JSONType, nullable=False),
        sa.Column("graph_payload", JSONType, nullable=False),
        sa.Column("validation_status", sa.String(length=48), nullable=False),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_incidents_analysis_run_id", "incidents", ["analysis_run_id"])
    op.create_index("ix_incidents_incident_id", "incidents", ["incident_id"])
    op.create_index("ix_incidents_severity", "incidents", ["severity"])
    op.create_index("ix_incidents_validation_status", "incidents", ["validation_status"])

    op.create_table(
        "incident_anomalies",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("incident_record_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("anomaly_id", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["incident_record_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_incident_anomalies_analysis_run_id", "incident_anomalies", ["analysis_run_id"])
    op.create_index("ix_incident_anomalies_anomaly_id", "incident_anomalies", ["anomaly_id"])
    op.create_index("ix_incident_anomalies_incident_record_id", "incident_anomalies", ["incident_record_id"])

    op.create_table(
        "correlation_relationships",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("incident_record_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("source_node", sa.String(length=256), nullable=False),
        sa.Column("target_node", sa.String(length=256), nullable=False),
        sa.Column("source_type", sa.String(length=48), nullable=False),
        sa.Column("target_type", sa.String(length=48), nullable=False),
        sa.Column("relationship_type", sa.String(length=64), nullable=False),
        sa.Column("evidence_status", sa.String(length=32), nullable=False),
        sa.Column("relationship_score", sa.Float(), nullable=False),
        sa.Column("time_delta_seconds", sa.Float(), nullable=True),
        sa.Column("evidence_refs", JSONType, nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["incident_record_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_correlation_relationships_analysis_run_id", "correlation_relationships", ["analysis_run_id"])
    op.create_index("ix_correlation_relationships_incident_record_id", "correlation_relationships", ["incident_record_id"])
    op.create_index("ix_correlation_relationships_relationship_type", "correlation_relationships", ["relationship_type"])

    op.create_table(
        "incident_timeline_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("incident_record_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_index", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.String(length=64), nullable=True),
        sa.Column("log_id", sa.String(length=64), nullable=True),
        sa.Column("anomaly_id", sa.String(length=64), nullable=True),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("component", sa.String(length=256), nullable=True),
        sa.Column("level", sa.String(length=32), nullable=True),
        sa.Column("event_id", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("resource_ids", JSONType, nullable=False),
        sa.Column("evidence_status", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("raw_log_excerpt", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["incident_record_id"], ["incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_incident_timeline_events_analysis_run_id", "incident_timeline_events", ["analysis_run_id"])
    op.create_index("ix_incident_timeline_events_incident_record_id", "incident_timeline_events", ["incident_record_id"])
    op.create_index("ix_incident_timeline_events_log_id", "incident_timeline_events", ["log_id"])

    op.create_table(
        "prediction_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("cutoff_timestamp", sa.String(length=64), nullable=True),
        sa.Column("horizon_minutes", JSONType, nullable=False),
        sa.Column("selected_model", sa.String(length=64), nullable=False),
        sa.Column("data_sufficiency_status", sa.String(length=64), nullable=False),
        sa.Column("backtest_summary", JSONType, nullable=False),
        sa.Column("supervised_status", sa.String(length=64), nullable=False),
        sa.Column("supervised_reason", sa.Text(), nullable=False),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_prediction_runs_analysis_run_id", "prediction_runs", ["analysis_run_id"])

    op.create_table(
        "predictions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("prediction_id", sa.String(length=64), nullable=False),
        sa.Column("prediction_timestamp", sa.String(length=64), nullable=True),
        sa.Column("cutoff_timestamp", sa.String(length=64), nullable=True),
        sa.Column("affected_service", sa.String(length=128), nullable=False),
        sa.Column("prediction_type", sa.String(length=64), nullable=False),
        sa.Column("predicted_issue", sa.String(length=512), nullable=False),
        sa.Column("forecast_horizon_minutes", sa.Integer(), nullable=False),
        sa.Column("risk_level", sa.String(length=32), nullable=False),
        sa.Column("risk_score", sa.Float(), nullable=False),
        sa.Column("score_type", sa.String(length=48), nullable=False),
        sa.Column("forecast_metrics", JSONType, nullable=False),
        sa.Column("precursor_signals", JSONType, nullable=False),
        sa.Column("supporting_anomaly_ids", JSONType, nullable=False),
        sa.Column("supporting_log_ids", JSONType, nullable=False),
        sa.Column("model_used", sa.String(length=64), nullable=False),
        sa.Column("confidence_rationale", sa.Text(), nullable=False),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("validation_status", sa.String(length=48), nullable=False),
        sa.Column("replay_actual_outcome", JSONType, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_predictions_affected_service", "predictions", ["affected_service"])
    op.create_index("ix_predictions_analysis_run_id", "predictions", ["analysis_run_id"])
    op.create_index("ix_predictions_prediction_id", "predictions", ["prediction_id"])
    op.create_index("ix_predictions_risk_level", "predictions", ["risk_level"])
    op.create_index("ix_predictions_validation_status", "predictions", ["validation_status"])

    op.create_table(
        "metric_forecasts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("prediction_record_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("metric_name", sa.String(length=128), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("history_points", JSONType, nullable=False),
        sa.Column("forecast_points", JSONType, nullable=False),
        sa.Column("threshold_value", sa.Float(), nullable=True),
        sa.Column("predicted_breach_timestamp", sa.String(length=64), nullable=True),
        sa.Column("backtest_mae", sa.Float(), nullable=True),
        sa.Column("backtest_rmse", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["prediction_record_id"], ["predictions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_metric_forecasts_analysis_run_id", "metric_forecasts", ["analysis_run_id"])
    op.create_index("ix_metric_forecasts_prediction_record_id", "metric_forecasts", ["prediction_record_id"])

    op.create_table(
        "risk_assessments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("cutoff_timestamp", sa.String(length=64), nullable=True),
        sa.Column("score_type", sa.String(length=48), nullable=False),
        sa.Column("composite_risk_score", sa.Float(), nullable=False),
        sa.Column("risk_level", sa.String(length=32), nullable=False),
        sa.Column("component_scores", JSONType, nullable=False),
        sa.Column("abstained", sa.Boolean(), nullable=False),
        sa.Column("abstain_reason", sa.Text(), nullable=True),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_risk_assessments_analysis_run_id", "risk_assessments", ["analysis_run_id"])

    op.create_table(
        "recommendations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("recommendation_id", sa.String(length=64), nullable=False),
        sa.Column("incident_id", sa.String(length=64), nullable=True),
        sa.Column("prediction_id", sa.String(length=64), nullable=True),
        sa.Column("anomaly_id", sa.String(length=64), nullable=True),
        sa.Column("priority", sa.String(length=32), nullable=False),
        sa.Column("action_type", sa.String(length=32), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("justification", sa.Text(), nullable=False),
        sa.Column("expected_impact", sa.Text(), nullable=False),
        sa.Column("preconditions", JSONType, nullable=False),
        sa.Column("verification_steps", JSONType, nullable=False),
        sa.Column("possible_risks", JSONType, nullable=False),
        sa.Column("requires_human_approval", sa.Boolean(), nullable=False),
        sa.Column("supporting_log_ids", JSONType, nullable=False),
        sa.Column("supporting_prediction_ids", JSONType, nullable=False),
        sa.Column("knowledge_source", sa.String(length=128), nullable=False),
        sa.Column("confidence_rationale", sa.Text(), nullable=False),
        sa.Column("limitations", JSONType, nullable=False),
        sa.Column("validation_status", sa.String(length=48), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_recommendations_analysis_run_id", "recommendations", ["analysis_run_id"])
    op.create_index("ix_recommendations_incident_id", "recommendations", ["incident_id"])
    op.create_index("ix_recommendations_prediction_id", "recommendations", ["prediction_id"])
    op.create_index("ix_recommendations_priority", "recommendations", ["priority"])
    op.create_index("ix_recommendations_recommendation_id", "recommendations", ["recommendation_id"])
    op.create_index("ix_recommendations_validation_status", "recommendations", ["validation_status"])

    op.create_table(
        "recommendation_validations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("finding_id", sa.String(length=64), nullable=False),
        sa.Column("finding_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=48), nullable=False),
        sa.Column("verified_claims", JSONType, nullable=False),
        sa.Column("unsupported_claims", JSONType, nullable=False),
        sa.Column("validation_errors", JSONType, nullable=False),
        sa.Column("target_agent", sa.String(length=64), nullable=True),
        sa.Column("reinvestigation_task", sa.Text(), nullable=True),
        sa.Column("evidence_required", JSONType, nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_recommendation_validations_analysis_run_id", "recommendation_validations", ["analysis_run_id"])
    op.create_index("ix_recommendation_validations_finding_id", "recommendation_validations", ["finding_id"])
    op.create_index("ix_recommendation_validations_finding_type", "recommendation_validations", ["finding_type"])

    op.create_table(
        "advisor_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_advisor_sessions_analysis_run_id", "advisor_sessions", ["analysis_run_id"])

    op.create_table(
        "advisor_messages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("analysis_run_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=24), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("cited_evidence", JSONType, nullable=False),
        sa.Column("unavailable_info", JSONType, nullable=False),
        sa.Column("needs_clarification", sa.Boolean(), nullable=False),
        sa.Column("llm_model", sa.String(length=128), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["advisor_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_advisor_messages_analysis_run_id", "advisor_messages", ["analysis_run_id"])
    op.create_index("ix_advisor_messages_session_id", "advisor_messages", ["session_id"])

    op.create_table(
        "advisor_tool_calls",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("sanitized_args", JSONType, nullable=False),
        sa.Column("output_summary", JSONType, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["message_id"], ["advisor_messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["session_id"], ["advisor_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_advisor_tool_calls_message_id", "advisor_tool_calls", ["message_id"])
    op.create_index("ix_advisor_tool_calls_session_id", "advisor_tool_calls", ["session_id"])

    op.create_table(
        "final_reports",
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
    op.drop_table("final_reports")
    op.drop_table("advisor_tool_calls")
    op.drop_table("advisor_messages")
    op.drop_table("advisor_sessions")
    op.drop_table("recommendation_validations")
    op.drop_table("recommendations")
    op.drop_table("risk_assessments")
    op.drop_table("metric_forecasts")
    op.drop_table("predictions")
    op.drop_table("prediction_runs")
    op.drop_table("incident_timeline_events")
    op.drop_table("correlation_relationships")
    op.drop_table("incident_anomalies")
    op.drop_table("incidents")
    op.drop_index("ix_analysis_runs_source_analysis_run_id", table_name="analysis_runs")
    op.drop_column("analysis_runs", "recommendations_count")
    op.drop_column("analysis_runs", "predicted_risks")
    op.drop_column("analysis_runs", "correlated_incidents")
    op.drop_column("analysis_runs", "cutoff_timestamp")
    op.drop_column("analysis_runs", "investigation_mode")
    op.drop_column("analysis_runs", "source_analysis_run_id")
