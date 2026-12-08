"""Initial LogPulse registry and job tracking schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-07 00:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db.base import JSONType

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "log_formats",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("format_signature", sa.String(length=256), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index("ix_log_formats_format_signature", "log_formats", ["format_signature"])
    op.create_index("ix_log_formats_name", "log_formats", ["name"])

    op.create_table(
        "schema_fields",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("field_name", sa.String(length=128), nullable=False),
        sa.Column("data_type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(length=64), nullable=True),
        sa.Column("field_category", sa.String(length=64), nullable=False),
        sa.Column("is_canonical", sa.Boolean(), nullable=False),
        sa.Column("nullable", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("field_name"),
    )
    op.create_index("ix_schema_fields_field_name", "schema_fields", ["field_name"])
    op.create_index("ix_schema_fields_is_canonical", "schema_fields", ["is_canonical"])

    op.create_table(
        "uploaded_files",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_path", sa.String(length=1024), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("detected_format", sa.String(length=128), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_uploaded_files_detected_format", "uploaded_files", ["detected_format"])
    op.create_index("ix_uploaded_files_file_hash", "uploaded_files", ["file_hash"])

    op.create_table(
        "parser_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("log_format_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("parser_type", sa.String(length=32), nullable=False),
        sa.Column("parser_configuration", JSONType, nullable=False),
        sa.Column("field_mappings", JSONType, nullable=False),
        sa.Column("pattern_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("validation_score", sa.Float(), nullable=False),
        sa.Column("validation_report", JSONType, nullable=False),
        sa.Column("generation_source", sa.String(length=32), nullable=False),
        sa.Column("llm_provider", sa.String(length=64), nullable=True),
        sa.Column("llm_model", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reuse_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["log_format_id"], ["log_formats.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("log_format_id", "version", name="uq_parser_versions_format_version"),
    )
    op.create_index("ix_parser_versions_log_format_id", "parser_versions", ["log_format_id"])
    op.create_index("ix_parser_versions_pattern_fingerprint", "parser_versions", ["pattern_fingerprint"])
    op.create_index("ix_parser_versions_status", "parser_versions", ["status"])
    op.create_index(
        "ix_parser_versions_status_fingerprint", "parser_versions", ["status", "pattern_fingerprint"]
    )

    op.create_table(
        "parser_fields",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("parser_version_id", sa.String(length=36), nullable=False),
        sa.Column("schema_field_id", sa.String(length=36), nullable=False),
        sa.Column("source_field", sa.String(length=128), nullable=True),
        sa.Column("extraction_rule", sa.Text(), nullable=True),
        sa.Column("example_values", JSONType, nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("is_required", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["parser_version_id"], ["parser_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["schema_field_id"], ["schema_fields.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("parser_version_id", "schema_field_id", name="uq_parser_fields_version_field"),
    )
    op.create_index("ix_parser_fields_parser_version_id", "parser_fields", ["parser_version_id"])
    op.create_index("ix_parser_fields_schema_field_id", "parser_fields", ["schema_field_id"])

    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("uploaded_file_id", sa.String(length=36), nullable=False),
        sa.Column("parser_version_id", sa.String(length=36), nullable=True),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_stage", sa.String(length=64), nullable=False),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("total_records", sa.Integer(), nullable=False),
        sa.Column("parsed_records", sa.Integer(), nullable=False),
        sa.Column("rejected_records", sa.Integer(), nullable=False),
        sa.Column("parsing_success_rate", sa.Float(), nullable=True),
        sa.Column("llm_invocation_count", sa.Integer(), nullable=False),
        sa.Column("parser_reused", sa.Boolean(), nullable=False),
        sa.Column("format_drift_detected", sa.Boolean(), nullable=False),
        sa.Column("output_csv_path", sa.String(length=1024), nullable=True),
        sa.Column("rejection_file_path", sa.String(length=1024), nullable=True),
        sa.Column("exploration_report_path", sa.String(length=1024), nullable=True),
        sa.Column("exploration_md_path", sa.String(length=1024), nullable=True),
        sa.Column("profile_json_path", sa.String(length=1024), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["parser_version_id"], ["parser_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["uploaded_file_id"], ["uploaded_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_processing_jobs_created_at", "processing_jobs", ["created_at"])
    op.create_index("ix_processing_jobs_parser_version_id", "processing_jobs", ["parser_version_id"])
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"])
    op.create_index("ix_processing_jobs_uploaded_file_id", "processing_jobs", ["uploaded_file_id"])

    op.create_table(
        "processing_job_parsers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("processing_job_id", sa.String(length=36), nullable=False),
        sa.Column("parser_version_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("matched_records", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["parser_version_id"], ["parser_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_processing_job_parsers_parser_version_id", "processing_job_parsers", ["parser_version_id"])
    op.create_index("ix_processing_job_parsers_processing_job_id", "processing_job_parsers", ["processing_job_id"])

    op.create_table(
        "parser_validation_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("parser_version_id", sa.String(length=36), nullable=True),
        sa.Column("processing_job_id", sa.String(length=36), nullable=True),
        sa.Column("tested_sample_count", sa.Integer(), nullable=False),
        sa.Column("passed_sample_count", sa.Integer(), nullable=False),
        sa.Column("validation_score", sa.Float(), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("diagnostics", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["parser_version_id"], ["parser_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_parser_validation_runs_parser_version_id", "parser_validation_runs", ["parser_version_id"])
    op.create_index("ix_parser_validation_runs_processing_job_id", "parser_validation_runs", ["processing_job_id"])

    op.create_table(
        "llm_discovery_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("processing_job_id", sa.String(length=36), nullable=True),
        sa.Column("log_format_id", sa.String(length=36), nullable=True),
        sa.Column("parser_version_id", sa.String(length=36), nullable=True),
        sa.Column("llm_provider", sa.String(length=64), nullable=False),
        sa.Column("llm_model", sa.String(length=128), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("validation_status", sa.String(length=32), nullable=False),
        sa.Column("validation_score", sa.Float(), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("raw_response", JSONType, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["log_format_id"], ["log_formats.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parser_version_id"], ["parser_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_llm_discovery_runs_log_format_id", "llm_discovery_runs", ["log_format_id"])
    op.create_index("ix_llm_discovery_runs_parser_version_id", "llm_discovery_runs", ["parser_version_id"])
    op.create_index("ix_llm_discovery_runs_processing_job_id", "llm_discovery_runs", ["processing_job_id"])


def downgrade() -> None:
    op.drop_table("llm_discovery_runs")
    op.drop_table("parser_validation_runs")
    op.drop_table("processing_job_parsers")
    op.drop_table("processing_jobs")
    op.drop_table("parser_fields")
    op.drop_table("parser_versions")
    op.drop_table("uploaded_files")
    op.drop_table("schema_fields")
    op.drop_table("log_formats")
