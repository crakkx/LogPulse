"""ORM model for versioned parsing rules associated with a log format."""
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, generate_uuid, utcnow

if TYPE_CHECKING:
    from app.models.llm_discovery_run import LLMDiscoveryRun
    from app.models.log_format import LogFormat
    from app.models.parser_field import ParserField
    from app.models.parser_validation_run import ParserValidationRun
    from app.models.processing_job import ProcessingJob, ProcessingJobParser


class ParserVersion(Base):
    __tablename__ = "parser_versions"
    __table_args__ = (
        UniqueConstraint("log_format_id", "version", name="uq_parser_versions_format_version"),
        Index("ix_parser_versions_status_fingerprint", "status", "pattern_fingerprint"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    log_format_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("log_formats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    parser_type: Mapped[str] = mapped_column(String(32), nullable=False, default="regex")
    parser_configuration: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    field_mappings: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    pattern_fingerprint: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    validation_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    validation_report: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    generation_source: Mapped[str] = mapped_column(String(32), nullable=False, default="builtin")
    llm_provider: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    llm_model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    reuse_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    log_format: Mapped["LogFormat"] = relationship(back_populates="versions")
    parser_fields: Mapped[List["ParserField"]] = relationship(
        back_populates="parser_version", cascade="all, delete-orphan"
    )
    validation_runs: Mapped[List["ParserValidationRun"]] = relationship(
        back_populates="parser_version", cascade="all, delete-orphan"
    )
    discovery_runs: Mapped[List["LLMDiscoveryRun"]] = relationship(back_populates="parser_version")
    processing_jobs: Mapped[List["ProcessingJob"]] = relationship(back_populates="parser_version")
    job_links: Mapped[List["ProcessingJobParser"]] = relationship(back_populates="parser_version")
