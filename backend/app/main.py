"""FastAPI application entrypoint with lifespan initialization and CORS."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.advisor import router as advisor_router
from app.api.routes.analysis import router as analysis_router
from app.api.routes.health import router as health_router
from app.api.routes.investigations import router as investigations_router
from app.api.routes.jobs import router as jobs_router
from app.api.routes.parsers import router as parsers_router
from app.api.routes.results import router as results_router
from app.api.routes.uploads import router as uploads_router
from app.core.config import get_settings
from app.db.base import Base
from app.db.compat import ensure_day2_schema
from app.db.session import get_engine, get_session_factory
from app.services.parser_registry.seed import seed_registry


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_data_dirs()
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    ensure_day2_schema(engine)
    with get_session_factory()() as db:
        seed_registry(db)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="LogPulse API",
        description="Adaptive LLM-Assisted Universal Log Extraction & Intelligence Platform",
        version="2.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router)
    app.include_router(uploads_router)
    app.include_router(jobs_router)
    app.include_router(parsers_router)
    app.include_router(results_router)
    app.include_router(analysis_router)
    app.include_router(investigations_router)
    app.include_router(advisor_router)
    return app


app = create_app()
