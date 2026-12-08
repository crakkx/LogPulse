"""SQLAlchemy 2.0 declarative base and shared column types."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


def generate_uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    """Base ORM model class."""

    type_annotation_map = {
        dict: JSONType,
        list: JSONType,
        datetime: DateTime(timezone=True),
    }
