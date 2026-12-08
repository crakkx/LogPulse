"""Application settings loaded from environment variables."""
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "LogPulse"
    app_env: str = "development"
    log_level: str = "INFO"

    # Database & Queue
    database_url: str = Field(
        default="postgresql+psycopg://logpulse:logpulse@localhost:5432/logpulse"
    )
    redis_url: str = Field(default="redis://localhost:6379/0")
    rq_queue_name: str = Field(default="logpulse_jobs")
    task_execution_mode: str = Field(default="auto")  # rq | inline | auto
    allow_local_bg_fallback: bool = Field(default=True)

    # Storage
    data_dir: str = Field(default=str(REPO_ROOT / "data"))
    max_upload_size_mb: int = Field(default=250, ge=1, le=2048)

    # LLM settings
    llm_provider: str = Field(default="mistral")  # mistral | openai | ollama | mock
    llm_model: str = Field(default="mistral-large-latest")
    llm_temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    llm_timeout_seconds: float = Field(default=45.0, ge=5.0, le=300.0)
    max_llm_refinements: int = Field(default=3, ge=1, le=5)
    redact_before_external_llm: bool = Field(default=True)

    mistral_api_key: str = Field(default="")
    mistral_base_url: str = Field(default="https://api.mistral.ai/v1")

    openai_api_key: str = Field(default="")
    openai_base_url: str = Field(default="https://api.openai.com/v1")

    ollama_base_url: str = Field(default="http://localhost:11434")
    ollama_model: str = Field(default="llama3.1:8b")

    # Parser guardrails & validation
    parser_validation_threshold: float = Field(default=0.95, ge=0.5, le=1.0)
    format_drift_threshold: float = Field(default=0.85, ge=0.1, le=1.0)
    regex_timeout_seconds: float = Field(default=0.05, ge=0.005, le=2.0)
    max_line_length: int = Field(default=32768, ge=1024, le=262144)
    max_sample_lines: int = Field(default=45, ge=10, le=200)
    max_llm_sample_lines: int = Field(default=20, ge=5, le=50)

    # Multi-Agent Day 1 + Day 2 Budgets & ML Settings
    max_agent_iterations: int = Field(default=18, ge=2, le=40)
    max_tool_calls: int = Field(default=120, ge=10, le=400)
    max_agent_llm_calls: int = Field(default=20, ge=2, le=100)
    max_reinvestigations: int = Field(default=2, ge=0, le=5)
    agent_timeout_seconds: float = Field(default=180.0, ge=15.0, le=900.0)
    embedding_model_name: str = Field(default="all-MiniLM-L6-v2")
    allow_offline_embedding_fallback: bool = Field(default=True)
    classification_schema_version: str = Field(default="v1")
    isolation_forest_seed: int = Field(default=42)
    default_window_sizes: str = Field(default="30,60")
    default_forecast_horizons: str = Field(default="1,5,10,15")
    max_correlation_window_seconds: float = Field(default=60.0, ge=5.0, le=600.0)
    max_advisor_tool_turns: int = Field(default=6, ge=1, le=12)

    # API & CORS
    backend_cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000"
    )

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.backend_cors_origins.split(",") if o.strip()]

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        return p

    @property
    def raw_dir(self) -> Path:
        return self.data_path / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_path / "processed"

    @property
    def rejected_dir(self) -> Path:
        return self.data_path / "rejected"

    @property
    def reports_dir(self) -> Path:
        return self.data_path / "reports"

    @property
    def analysis_dir(self) -> Path:
        return self.data_path / "analysis"

    @property
    def parsed_window_sizes(self) -> List[int]:
        out: List[int] = []
        for x in self.default_window_sizes.split(","):
            s = x.strip()
            if s.isdigit() and int(s) > 0:
                out.append(int(s))
        return out or [30, 60]

    @property
    def parsed_forecast_horizons(self) -> List[int]:
        out: List[int] = []
        for x in self.default_forecast_horizons.split(","):
            s = x.strip()
            if s.isdigit() and int(s) > 0:
                out.append(int(s))
        return out or [1, 5, 10, 15]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def ensure_data_dirs(self) -> None:
        for d in (
            self.raw_dir,
            self.processed_dir,
            self.rejected_dir,
            self.reports_dir,
            self.analysis_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_data_dirs()
    return settings
