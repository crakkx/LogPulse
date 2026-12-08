"""ORM models for log processing jobs and mixed-format parser associations."""
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, generate_uuid, utcnow

if TYPE_CHECKING:
    from app.models.llm_discovery_run import LLMDiscoveryRun
    from app.models.parser_validation_run import ParserValidationRun
    from app.models.parser_version import ParserVersion
    from app.models.uploaded_file import UploadedFile


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    uploaded_file_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("uploaded_files.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parser_version_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("parser_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    run_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parsed_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parsing_success_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    llm_invocation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parser_reused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    format_drift_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    output_csv_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    rejection_file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    exploration_report_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    exploration_md_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    profile_json_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    uploaded_file: Mapped["UploadedFile"] = relationship(back_populates="processing_jobs")
    parser_version: Mapped[Optional["ParserVersion"]] = relationship(back_populates="processing_jobs")
    parser_links: Mapped[List["ProcessingJobParser"]] = relationship(
        back_populates="processing_job", cascade="all, delete-orphan"
    )
    validation_runs: Mapped[List["ParserValidationRun"]] = relationship(back_populates="processing_job")
    discovery_runs: Mapped[List["LLMDiscoveryRun"]] = relationship(back_populates="processing_job")


class ProcessingJobParser(Base):
    __tablename__ = "processing_job_parsers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    processing_job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parser_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("parser_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="primary")  # primary | variant
    matched_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    processing_job: Mapped["ProcessingJob"] = relationship(back_populates="parser_links")
    parser_version: Mapped["ParserVersion"] = relationship(back_populates="job_links")
