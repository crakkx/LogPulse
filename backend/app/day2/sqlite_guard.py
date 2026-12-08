"""SQLite safety for local runs (no effect on PostgreSQL / the Docker setup).

Problem: Day 1 runs two agents in parallel threads that both write to the database. On SQLite,
two transactions that each read and then try to write can deadlock, and SQLite reports that
instantly as "database is locked" (the busy timeout does not help in that case).

Fix, without editing any Day 1 file:
  * every SQLite connection gets WAL mode (readers never block the writer) + a 60 s busy timeout;
  * inside background analysis jobs, transactions start with BEGIN IMMEDIATE, so writers queue up
    instead of deadlocking. Web requests keep normal (deferred) transactions, so a long-lived
    reader such as the live progress stream never blocks the analysis.
The "inside a job" flag is a ContextVar, which LangGraph carries into its parallel branches.
"""
import contextvars
import functools
from typing import Any, Callable

from sqlalchemy import event
from sqlalchemy.engine import Engine

_immediate = contextvars.ContextVar("logpulse_sqlite_immediate", default=False)
_installed = False


def _is_sqlite(dbapi_conn: Any) -> bool:
    return type(dbapi_conn).__module__.startswith("sqlite3")


def set_immediate_default(value: bool) -> None:
    """For command-line scripts: make every transaction in this process start IMMEDIATE."""
    _immediate.set(value)


def immediate_writes(fn: Callable) -> Callable:
    """Decorator: run ``fn`` with BEGIN IMMEDIATE transactions (only matters on SQLite)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        token = _immediate.set(True)
        try:
            return fn(*args, **kwargs)
        finally:
            _immediate.reset(token)

    return wrapper


def install() -> None:
    """Register the SQLite connection hooks once and protect the existing Day 1 background jobs."""
    global _installed
    if _installed:
        return
    _installed = True

    @event.listens_for(Engine, "connect")
    def _sqlite_on_connect(dbapi_conn, _record):  # pragma: no cover - exercised via integration
        if _is_sqlite(dbapi_conn):
            dbapi_conn.isolation_level = None  # SQLAlchemy emits BEGIN itself (see below)
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=60000")
            cur.close()

    @event.listens_for(Engine, "begin")
    def _sqlite_on_begin(conn):  # pragma: no cover - exercised via integration
        if _is_sqlite(conn.connection.dbapi_connection):
            conn.exec_driver_sql("BEGIN IMMEDIATE" if _immediate.get() else "BEGIN")

    # Wrap the existing Day 1 job functions (used by the website's "Start Analysis Run" and uploads)
    # so they also get immediate transactions when they run in a local background thread.
    try:
        import app.workers.queue as queue_mod
        import app.workers.tasks as tasks_mod

        for name in ("run_analysis_task", "run_processing_job"):
            original = getattr(tasks_mod, name, None)
            if original is not None and not getattr(original, "_sqlite_guarded", False):
                guarded = immediate_writes(original)
                guarded._sqlite_guarded = True  # type: ignore[attr-defined]
                setattr(tasks_mod, name, guarded)
                if getattr(queue_mod, name, None) is original:
                    setattr(queue_mod, name, guarded)
    except Exception:
        pass
