from __future__ import annotations

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    environment: str = "development"
    database_url: str = "postgresql+asyncpg://productos_app:productos_app@localhost:5432/productos"
    migration_database_url: str = "postgresql+psycopg2://productos:productos@localhost:5432/productos"
    app_db_password: str = "productos_app"
    redis_url: str = ""
    cors_origins: str = "http://localhost:3000"

    # security
    jwt_secret: str = "dev-only-secret-change-me-dev-only-secret"
    jwt_issuer: str = "productos"
    jwt_audience: str = "productos-api"
    access_token_minutes: int = 12 * 60
    mcp_token_seconds: int = 120
    secrets_key: str = ""  # Fernet key. Derived from jwt_secret in dev when empty.
    rate_limit_per_minute: int = 240
    approval_ttl_hours: int = 72

    # llm
    llm_provider: str = "mock"
    llm_fallback_provider: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    llm_model_primary: str = "claude-sonnet-5-5"
    llm_model_fast: str = "claude-haiku-5-5"
    openai_model_primary: str = "gpt-4.1"
    openai_model_fast: str = "gpt-4.1-mini"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    investigation_token_budget: int = 200_000
    # USD per 1M tokens (input, output); override via env if pricing changes
    price_input_per_mtok: float = 3.0
    price_output_per_mtok: float = 15.0

    # embeddings
    embedding_provider: str = "hash"
    embedding_dim: int = 384
    openai_embedding_model: str = "text-embedding-3-small"
    use_pgvector: bool = True

    # orchestration
    checkpointer: str = "memory"  # memory | postgres
    checkpoint_dsn: str = ""  # psycopg-style DSN; derived from migration_database_url when empty
    mcp_transport: str = "inprocess"
    mcp_base_url: str = "http://localhost:9000"
    max_plan_tasks: int = 8
    max_tool_calls_per_agent: int = 12
    tool_timeout_seconds: float = 20.0
    tool_max_retries: int = 2
    agent_timeout_seconds: float = 90.0
    investigation_deadline_seconds: float = 240.0
    graph_recursion_limit: int = 40
    enable_market_intel: bool = True
    enable_fault_injection: bool = False

    # ingestion / governance
    data_retention_days: int = 365
    stale_after_days: int = 30
    webhook_secret_header: str = "x-signature"

    # queue
    queue_poll_seconds: float = 1.0
    job_max_attempts: int = 3
    run_worker_in_api: bool = True  # convenient for single-container dev; disable when running a dedicated worker

    otel_exporter_otlp_endpoint: str = ""

    @field_validator("cors_origins")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"prod", "production"}

    @property
    def psycopg_dsn(self) -> str:
        if self.checkpoint_dsn:
            return self.checkpoint_dsn
        return self.migration_database_url.replace("postgresql+psycopg2://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production:
        if s.jwt_secret.startswith("dev-only") or len(s.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be set to a strong value in production")
        if s.enable_fault_injection:
            raise RuntimeError("ENABLE_FAULT_INJECTION must be false in production")
        if not s.secrets_key:
            raise RuntimeError("SECRETS_KEY must be set in production")
    return s


settings = get_settings()
