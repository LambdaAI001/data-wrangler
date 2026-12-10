"""Application settings, loaded from environment variables (prefix ``BELLA_``)."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import SettingsConfigDict

from app.core.llm_settings import LLMSettings, ModelPrice, Provider

__all__ = ["Environment", "ModelPrice", "Provider", "Settings", "get_settings"]


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(LLMSettings):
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
    # One Python process per answer, so variables persist from run to run. Off: every run
    # starts afresh (slower, and the model must recompute what it already had).
    executor_sessions: bool = True
    executor_max_tables: int = Field(default=3, ge=0)
    """Tables one run may keep with save_table (see app.services.saved_tables)."""
    executor_max_table_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    """The largest table save_table keeps, as Parquet."""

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
    # Executions the sandbox runs at once; each worker queues the rest before sending.
    sandbox_slots: int = Field(default=1, ge=1)
    # How long to wait for a free sandbox session before running statelessly instead.
    sandbox_session_wait_s: float = Field(default=5.0, ge=0)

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

    # Agent
    agent_max_steps: int = Field(default=20, ge=1)
    agent_history_messages: int = Field(default=20, ge=0)
    agent_earlier_work_answers: int = Field(default=3, ge=0)
    """How many recent answers get notes on their code and output in the next question."""
    agent_earlier_work_max_chars: int = Field(default=6_000, ge=0)
    agent_tool_result_max_chars: int = Field(default=8_000, ge=500)
    agent_run_timeout_s: float = Field(default=600.0, gt=0)
    agent_deep_max_steps: int = Field(default=40, ge=1)
    """Deep analysis: more room to plan, work and revise."""
    agent_deep_run_timeout_s: float = Field(default=1500.0, gt=0)
    agent_context_high_tokens: int = Field(default=60_000, ge=0)
    """Past this estimated prompt size, an answer's oldest tool outputs are shortened (down
    to ``agent_context_low_tokens``); 0 turns the budget off. See app.agent.budget."""
    agent_context_low_tokens: int = Field(default=36_000, ge=1)
    agent_figure_check: Literal["enforce", "record", "off"] = "enforce"
    """"No number without code": ``enforce`` sends an answer back once when a figure in it
    appears in no output, question or conversation; ``record`` only records such figures."""

    agent_resume: bool = True
    """Checkpoint answers after every step, so one whose worker stops (a deploy, a crash)
    is finished by another worker instead of lost. See app.agent.checkpoint."""

    @property
    def turn_attempts(self) -> int:
        """Attempts a turn gets: a resumed answer is a second attempt."""
        return 2 if self.agent_resume else 1

    @property
    def longest_turn_s(self) -> float:
        """The longest a turn may take from question to answer (deep analysis included):
        every attempt, plus the lease that must expire before a crashed one is retried."""
        attempt = max(self.agent_run_timeout_s, self.agent_deep_run_timeout_s)
        if self.turn_attempts == 1:
            return attempt
        return self.turn_attempts * attempt + self.job_lease_s

    privacy_enabled: bool = True
    """Mask personal data (Presidio) in everything sent to the language model."""
    privacy_spacy_model: str = "en_core_web_lg"
    privacy_score_threshold: float = Field(default=0.4, ge=0, le=1)
    privacy_name_model: str = ""
    """A multilingual model finding names spaCy's English model misses (Swahili, Sheng): a
    directory exported by scripts/export_name_model.py; empty uses spaCy alone. Needs the
    optional ``names`` dependencies. The worker image has them and the model (see
    app/privacy/names.py)."""
    privacy_min_group_size: int = Field(default=5, ge=0, le=100)
    """Aggregates over fewer rows of data about people are hidden from the model (see
    SmallGroups in app/executor/runner.py); 0 turns this off. Workspaces may override it."""
    follow_ups_enabled: bool = True
    """Suggest three follow-up questions after each answer (one short extra model call)."""
    follow_ups_timeout_s: float = Field(default=30.0, gt=0)
    agent_max_datasets: int = Field(default=50, ge=1)
    agent_saved_tables_max: int = Field(default=20, ge=0)
    """Tables one conversation may keep (save_table); 0 turns saving off."""
    agent_glossary_max_chars: int = Field(default=12_000, ge=0)
    """Glossary text sent with each question (about 3k tokens); terms it uses go first."""
    glossary_max_terms: int = Field(default=500, ge=1)

    # Conversations
    message_max_chars: int = Field(default=10_000, ge=1)
    sse_heartbeat_s: float = Field(default=15.0, gt=0)
    turn_queue_timeout_s: float = Field(default=300.0, gt=0)
    """How long a streaming client waits for a worker to start its turn."""
    turn_events_retention_s: int = Field(default=3600, gt=0)

    @model_validator(mode="after")
    def _context_budget_is_a_range(self) -> "Settings":
        if self.agent_context_high_tokens and (
            self.agent_context_low_tokens >= self.agent_context_high_tokens
        ):
            raise ValueError("BELLA_AGENT_CONTEXT_LOW_TOKENS must be below _HIGH_TOKENS.")
        return self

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
