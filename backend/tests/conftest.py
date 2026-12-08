"""Shared Pytest fixtures with isolated SQLite DB, inline execution mode, and temp data dir."""
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    db_path = tmp_path / "test_logpulse.db"
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("TASK_EXECUTION_MODE", "inline")
    monkeypatch.setenv("ALLOW_LOCAL_BG_FALLBACK", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mistral")
    monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
    monkeypatch.setenv("PARSER_VALIDATION_THRESHOLD", "0.95")

    from app.core.config import get_settings
    from app.db.base import Base
    from app.db.session import get_engine, get_session_factory, reset_db_engine
    from app.services.parser_registry.seed import seed_registry

    get_settings.cache_clear()
    reset_db_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        seed_registry(db)

    yield {
        "db_path": db_path,
        "data_dir": data_dir,
        "session_factory": get_session_factory(),
    }

    reset_db_engine(None)
    get_settings.cache_clear()


@pytest.fixture()
def client(test_env):
    from app.main import create_app

    app = create_app()
    with TestClient(app) as tc:
        yield tc
