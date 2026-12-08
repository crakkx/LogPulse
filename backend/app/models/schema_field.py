"""ORM models for canonical & dynamic schema fields and parser field associations."""
from datetime import datetime
from typing import TYPE_CHECKING, Any, List, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, generate_uuid, utcnow

if TYPE_CHECKING:
    from app.models.parser_version import ParserVersion


class SchemaField(Base):
    __tablename__ = "schema_fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    field_name: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    data_type: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    unit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    field_category: Mapped[str] = mapped_column(String(64), nullable=False, default="attribute")
    is_canonical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    nullable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    parser_fields: Mapped[List["ParserField"]] = relationship(
        back_populates="schema_field", cascade="all, delete-orphan"
    )


class ParserField(Base):
    __tablename__ = "parser_fields"
    __table_args__ = (
        UniqueConstraint("parser_version_id", "schema_field_id", name="uq_parser_fields_version_field"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    parser_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("parser_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    schema_field_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("schema_fields.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_field: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    extraction_rule: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    example_values: Mapped[List[Any]] = mapped_column(JSONType, nullable=False, default=list)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    parser_version: Mapped["ParserVersion"] = relationship(back_populates="parser_fields")
    schema_field: Mapped["SchemaField"] = relationship(back_populates="parser_fields")
