"""SQLAlchemy engine and session management with parallel-safe SQLite WAL locking."""
from contextlib import contextmanager
import threading
from collections.abc import Generator, Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

SQLITE_WRITE_LOCK = threading.Lock()


@contextmanager
def sqlite_write_guard(db: Session) -> Iterator[None]:
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "sqlite":
        with SQLITE_WRITE_LOCK:
            yield
    else:
        yield


def build_engine(database_url: str | None = None):
    url = database_url or get_settings().database_url
    connect_args = {}
    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 30.0
    engine = create_engine(
        url,
        pool_pre_ping=True,
        connect_args=connect_args,
        future=True,
    )
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


def safe_commit(db: Session) -> None:
    """Serialize SQLite commits across parallel LangGraph worker threads cleanly."""
    with sqlite_write_guard(db):
        db.commit()


_engine = None
_SessionLocal = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session_factory():
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(
            bind=get_engine(),
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    return _SessionLocal


def reset_db_engine(database_url: str | None = None) -> None:
    """Reset cached engine/session factory (useful in tests)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = build_engine(database_url) if database_url else None
    _SessionLocal = None


def get_db() -> Generator[Session, None, None]:
    session_factory = get_session_factory()
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
