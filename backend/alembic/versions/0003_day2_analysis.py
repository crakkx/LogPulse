"""Day 2 correlation, prediction, and recommendation tables.

Revision ID: 0003_day2_analysis
Revises: 0002_multi_agent_day1
Create Date: 2026-12-08 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db.base import JSONType

revision: str = "0003_day2_analysis"
down_revision: Union[str, Sequence[str], None] = "0002_multi_agent_day1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "correlated_event_groups",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("analysis_run_id", sa.String(36), nullable=False),
        sa.Column("group_label", sa.String(256), nullable=False),
        sa.Column("affected_services", JSONType, nullable=False),
        sa.Column("anomaly_ids", JSONType, nullable=False),
        sa.Column("window_start", sa.String(64), nullable=True),
        sa.Column("window_end", sa.String(64), nullable=True),
        sa.Column("correlation_type", sa.String(64), nullable=False),
        sa.Column("event_timeline", JSONType, nullable=False),
        sa.Column("context_enrichment", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_corr_groups_run_id", "correlated_event_groups", ["analysis_run_id"])

    op.create_table(
        "incident_predictions",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("analysis_run_id", sa.String(36), nullable=False),
        sa.Column("correlated_group_id", sa.String(36), nullable=True),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("risk_level", sa.String(16), nullable=False),
        sa.Column("risk_score", sa.Float(), nullable=False),
        sa.Column("affected_services", JSONType, nullable=False),
        sa.Column("prediction_basis", JSONType, nullable=False),
        sa.Column("time_to_failure_estimate", sa.String(128), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("trend_direction", sa.String(32), nullable=False),
        sa.Column("evidence_summary", sa.Text(), nullable=False),
        sa.Column("supporting_anomaly_ids", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["correlated_group_id"], ["correlated_event_groups.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_incident_predictions_run_id", "incident_predictions", ["analysis_run_id"])

    op.create_table(
        "remediation_recommendations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("analysis_run_id", sa.String(36), nullable=False),
        sa.Column("prediction_id", sa.String(36), nullable=True),
        sa.Column("action_title", sa.String(512), nullable=False),
        sa.Column("action_description", sa.Text(), nullable=False),
        sa.Column("action_type", sa.String(64), nullable=False),
        sa.Column("priority", sa.String(16), nullable=False),
        sa.Column("target_service", sa.String(256), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("expected_impact", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("evidence_refs", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["analysis_run_id"], ["analysis_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["prediction_id"], ["incident_predictions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_remediation_recs_run_id", "remediation_recommendations", ["analysis_run_id"])


def downgrade() -> None:
    op.drop_table("remediation_recommendations")
    op.drop_table("incident_predictions")
    op.drop_table("correlated_event_groups")
