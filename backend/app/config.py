"""Central app configuration, loaded from environment / .env."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "production"] = "development"

    google_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_embedding_model: str = "models/gemini-embedding-001"

    # --- Chat model used by the agents ---
    llm_provider: Literal["groq", "gemini"] = "groq"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_reasoning_effort: Literal["low", "medium", "high"] = "low"
    groq_structured_output: Literal["json_schema", "json_object"] = "json_schema"
    llm_timeout_seconds: int = 40

    github_token: str = ""
    tavily_api_key: str = ""

    knowledge_base_dir: str = str(BASE_DIR / "data" / "knowledge_base")
    seed_on_startup: bool = False

    # --- LLM output handling ---
    llm_output_mode: Literal["structured", "legacy"] = "structured"
    llm_max_attempts: int = Field(default=2, ge=1, le=4)
    llm_retry_max_wait_seconds: float = Field(default=60, ge=0, le=120)
    quota_enabled: bool = True
    groq_tokens_per_minute: int = Field(default=8000, ge=1)
    groq_tokens_per_day: int = Field(default=200000, ge=1)
    groq_requests_per_minute: int = Field(default=30, ge=1)
    groq_requests_per_day: int = Field(default=1000, ge=1)
    llm_max_output_tokens: int = Field(default=3072, ge=256, le=16384)
    analysis_deadline_seconds: int = Field(default=180, ge=20, le=600)
    analysis_max_automatic_retries: int = Field(default=4, ge=0, le=10)
    analysis_parallel_followups: bool = False
    rag_context_max_chars: int = Field(default=3200, ge=500, le=12000)

    # --- Auth ---
    google_client_id: str = ""
    jwt_secret_key: str = "change-me-in-.env"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    max_upload_mb: int = 5
    database_url: str = ""

    cors_origins: str = "http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def llm_model_name(self) -> str:
        return self.groq_model if self.llm_provider == "groq" else self.gemini_model

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, v: str) -> str:
        # Neon/Render hand out postgres:// or postgresql://; SQLAlchemy needs the driver.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                v = "postgresql+psycopg://" + v[len(prefix) :]
                break
        try:
            url = make_url(v)
        except ArgumentError as exc:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL URL") from exc
        if url.drivername != "postgresql+psycopg" or not url.database:
            raise ValueError(
                "DATABASE_URL must use PostgreSQL with psycopg and specify a database"
            )
        return v

    @model_validator(mode="after")
    def _require_production_settings(self) -> Self:
        if self.environment != "production":
            return self
        problems: list[str] = []
        if not self.google_api_key:
            problems.append("GOOGLE_API_KEY is required")
        if self.llm_provider == "groq" and not self.groq_api_key:
            problems.append("GROQ_API_KEY is required when LLM_PROVIDER=groq")
        if not self.google_client_id:
            problems.append("GOOGLE_CLIENT_ID is required (Google sign-in)")
        if self.jwt_secret_key == "change-me-in-.env" or len(self.jwt_secret_key) < 32:
            problems.append("JWT_SECRET_KEY must be a random string of 32+ characters")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true in production")
        if any("localhost" in o for o in self.cors_origin_list):
            problems.append("CORS_ORIGINS must not contain localhost in production")
        if problems:
            raise ValueError(
                "Invalid production configuration:\n- " + "\n- ".join(problems)
            )
        return self


settings = Settings()

Path(settings.knowledge_base_dir).mkdir(parents=True, exist_ok=True)
