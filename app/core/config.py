"""Application settings, loaded from environment variables (prefix ``BELLA_``)."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class ModelPrice(BaseModel):
    """USD per million tokens. Set from your provider's price list."""

    input_per_million: float = Field(ge=0)
    output_per_million: float = Field(ge=0)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BELLA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_name: str = "Bella"
    environment: Environment = Environment.LOCAL
    log_level: LogLevel = "INFO"
    log_json: bool = True
    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=list)
    health_check_timeout_s: float = Field(default=2.0, gt=0)
    shutdown_grace_s: float = Field(default=30.0, ge=0)

    # PostgreSQL
    database_url: SecretStr
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)

    # Redis
    redis_url: SecretStr

    # Object storage (any S3-compatible service; leave endpoint empty for AWS S3)
    storage_endpoint_url: str | None = None
    storage_region: str = "us-east-1"
    storage_access_key: SecretStr
    storage_secret_key: SecretStr
    storage_bucket: str = "bella-datasets"
    storage_max_attempts: int = Field(default=5, ge=1)
    storage_connect_timeout_s: float = Field(default=5.0, gt=0)
    storage_read_timeout_s: float = Field(default=60.0, gt=0)

    # Datasets
    max_upload_bytes: int = Field(default=1024 * 1024 * 1024, gt=0)
    max_xlsx_upload_bytes: int = Field(default=200 * 1024 * 1024, gt=0)
    """Excel is parsed in memory (unlike CSV, JSON and Parquet), so it has a lower cap."""
    dataset_job_max_attempts: int = Field(default=3, ge=1)
    duckdb_memory_limit: str = "1GB"
    duckdb_threads: int = Field(default=2, ge=1)
    max_request_body_bytes: int = Field(default=1024 * 1024, gt=0)
    """Limit for every non-upload request body (JSON)."""
    max_xlsx_uncompressed_bytes: int = Field(default=512 * 1024 * 1024, gt=0)
    max_xlsx_entries: int = Field(default=10_000, gt=0)
    profile_sample_rows: int = Field(default=5, ge=0, le=50)

    # Code execution (see app/executor/subprocess.py: not a security boundary)
    executor_timeout_s: float = Field(default=60.0, gt=0)
    executor_memory_mb: int = Field(default=2048, ge=256)
    executor_max_output_chars: int = Field(default=20_000, ge=1_000)
    executor_max_artifacts: int = Field(default=5, ge=0)
    executor_max_artifact_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    executor_eager_load_max_bytes: int = Field(default=200 * 1024 * 1024, ge=0)
    """Datasets whose Parquet file is larger are not preloaded; the agent queries them
    with sql() instead (DuckDB, without loading the whole table into memory)."""

    # Rate limits, per user (0 disables a limit)
    rate_limit_requests_per_minute: int = Field(default=300, ge=0)
    rate_limit_messages_per_minute: int = Field(default=10, ge=0)
    rate_limit_messages_per_day: int = Field(default=500, ge=0)
    rate_limit_uploads_per_hour: int = Field(default=60, ge=0)

    # Code sandbox. "subprocess" runs code locally (development only: not a security
    # boundary); "sandbox" sends it to the isolated sandbox service.
    executor_backend: Literal["subprocess", "sandbox"] = "subprocess"
    sandbox_url: str = "http://sandbox:8090"
    sandbox_token: SecretStr | None = None

    # Background workers
    worker_concurrency: int = Field(default=4, ge=1)
    worker_poll_interval_s: float = Field(default=1.0, gt=0)
    job_lease_s: float = Field(default=60.0, gt=0)
    job_retry_base_s: float = Field(default=5.0, ge=0)
    worker_shutdown_grace_s: float = Field(default=300.0, ge=0)
    worker_cache_dir: str | None = None
    """Where workers cache dataset Parquet files (default: a directory under the temp dir)."""
    worker_cache_max_bytes: int = Field(default=5 * 1024 * 1024 * 1024, gt=0)
    """On shutdown, running jobs (answers can take minutes) get this long to finish."""

    # Database connections (importing query results as datasets)
    secrets_keys: list[SecretStr] = Field(default_factory=list)
    """Fernet keys encrypting stored credentials; the first encrypts, all decrypt.
    Generate one with: python -c "from app.connectors.secrets import generate_key as g; print(g())"
    """
    connection_allowed_hosts: list[str] = Field(default_factory=list)
    """Hostnames connections may reach even if they resolve to private addresses."""
    connection_allowed_networks: list[str] = Field(default_factory=list)
    """CIDR networks connections may reach even though they are private (e.g. a VPN)."""
    connection_connect_timeout_s: int = Field(default=10, ge=1)
    connection_query_timeout_s: int = Field(default=300, ge=1)
    connection_max_rows: int = Field(default=10_000_000, ge=1)

    # Telemetry (OpenTelemetry over OTLP/HTTP)
    otel_enabled: bool = False
    otel_endpoint: str = "http://localhost:4318"
    otel_metrics_interval_s: float = Field(default=15.0, gt=0)

    # Authentication (OIDC access tokens from Keycloak)
    auth_issuer: str = "http://localhost:8080/realms/bella"
    auth_jwks_url: str | None = None
    """Where to fetch signing keys; defaults to the issuer's. Differs in Docker, where the
    API reaches Keycloak by service name while tokens name the public URL as issuer."""
    auth_audience: str = "bella-api"
    auth_platform_admin_role: str = "bella-admin"
    """Keycloak realm role granting the platform admin API (all workspaces)."""
    auth_leeway_s: int = Field(default=30, ge=0)
    auth_jwks_cache_s: int = Field(default=300, ge=10)

    # LLM provider: NVIDIA NIM (OpenAI-compatible API)
    nvidia_api_key: SecretStr | None = None
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_model: str = "poolside/laguna-xs-2.1"
    llm_fallback_model: str | None = "minimaxai/minimax-m3.1-flash"
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_max_tokens: int = Field(default=4096, ge=1)
    llm_timeout_s: float = Field(default=120.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)

    llm_prices: dict[str, ModelPrice] = Field(default_factory=dict)
    """Per-model prices for cost estimates, e.g. BELLA_LLM_PRICES='{"model/name":
    {"input_per_million": 2.0, "output_per_million": 6.0}}'. Unpriced models report no
    cost rather than a guessed one."""

    # Agent
    agent_max_steps: int = Field(default=20, ge=1)
    agent_history_messages: int = Field(default=20, ge=0)
    agent_tool_result_max_chars: int = Field(default=8_000, ge=500)
    agent_run_timeout_s: float = Field(default=600.0, gt=0)
    privacy_enabled: bool = True
    """Mask personal data (Presidio) in everything sent to the language model."""
    privacy_spacy_model: str = "en_core_web_lg"
    privacy_score_threshold: float = Field(default=0.4, ge=0, le=1)
    follow_ups_enabled: bool = True
    """Suggest three follow-up questions after each answer (one short extra model call)."""
    follow_ups_timeout_s: float = Field(default=30.0, gt=0)
    agent_max_datasets: int = Field(default=50, ge=1)

    # Conversations
    message_max_chars: int = Field(default=10_000, ge=1)
    sse_heartbeat_s: float = Field(default=15.0, gt=0)
    turn_queue_timeout_s: float = Field(default=300.0, gt=0)
    """How long a streaming client waits for a worker to start its turn."""
    turn_events_retention_s: int = Field(default=3600, gt=0)

    @field_validator("nvidia_api_key", mode="after")
    @classmethod
    def _blank_key_is_unset(cls, value: SecretStr | None) -> SecretStr | None:
        # `BELLA_NVIDIA_API_KEY=` (as in .env.example) must read as "not configured".
        if value is None or not value.get_secret_value().strip():
            return None
        return value

    @model_validator(mode="after")
    def _sandbox_needs_token(self) -> "Settings":
        if self.executor_backend == "sandbox" and self.sandbox_token is None:
            raise ValueError("BELLA_SANDBOX_TOKEN is required when the executor is the sandbox.")
        if self.is_production and self.executor_backend != "sandbox":
            raise ValueError("Production must run code in the sandbox (BELLA_EXECUTOR_BACKEND).")
        return self

    @property
    def jwks_url(self) -> str:
        return self.auth_jwks_url or f"{self.auth_issuer}/protocol/openid-connect/certs"

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    """Return process-wide settings. Required values come from the environment."""
    return Settings()
