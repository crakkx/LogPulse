"""ORM models for parser validation runs and LLM discovery audit runs."""
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, generate_uuid, utcnow

if TYPE_CHECKING:
    from app.models.log_format import LogFormat
    from app.models.parser_version import ParserVersion
    from app.models.processing_job import ProcessingJob


class ParserValidationRun(Base):
    __tablename__ = "parser_validation_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    parser_version_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("parser_versions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    processing_job_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("processing_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tested_sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    validation_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    diagnostics: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    parser_version: Mapped[Optional["ParserVersion"]] = relationship(back_populates="validation_runs")
    processing_job: Mapped[Optional["ProcessingJob"]] = relationship(back_populates="validation_runs")


class LLMDiscoveryRun(Base):
    __tablename__ = "llm_discovery_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    processing_job_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("processing_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    log_format_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("log_formats.id", ondelete="SET NULL"), nullable=True, index=True
    )
    parser_version_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("parser_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    llm_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    llm_model: Mapped[str] = mapped_column(String(128), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    validation_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    error_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    raw_response: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    processing_job: Mapped[Optional["ProcessingJob"]] = relationship(back_populates="discovery_runs")
    log_format: Mapped[Optional["LogFormat"]] = relationship(back_populates="discovery_runs")
    parser_version: Mapped[Optional["ParserVersion"]] = relationship(back_populates="discovery_runs")
