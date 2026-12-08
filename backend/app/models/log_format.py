"""ORM model for recognized log formats."""
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, generate_uuid, utcnow

if TYPE_CHECKING:
    from app.models.llm_discovery_run import LLMDiscoveryRun
    from app.models.parser_version import ParserVersion


class LogFormat(Base):
    __tablename__ = "log_formats"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    format_signature: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="builtin")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    versions: Mapped[List["ParserVersion"]] = relationship(
        back_populates="log_format", cascade="all, delete-orphan", order_by="ParserVersion.version.desc()"
    )
    discovery_runs: Mapped[List["LLMDiscoveryRun"]] = relationship(back_populates="log_format")
