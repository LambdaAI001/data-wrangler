"""Application settings, loaded from environment variables (prefix ``BELLA_``)."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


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

    # Datasets
    max_upload_bytes: int = Field(default=100 * 1024 * 1024, gt=0)
    profile_sample_rows: int = Field(default=5, ge=0, le=50)

    # Code execution (see app/executor/subprocess.py: not a security boundary)
    executor_timeout_s: float = Field(default=60.0, gt=0)
    executor_memory_mb: int = Field(default=2048, ge=256)
    executor_max_output_chars: int = Field(default=20_000, ge=1_000)
    executor_max_artifacts: int = Field(default=5, ge=0)
    executor_max_artifact_bytes: int = Field(default=5 * 1024 * 1024, gt=0)

    # Development workspace: every request uses it until authentication arrives in Phase 2.
    dev_workspace_id: UUID = UUID("00000000-0000-4000-8000-000000000001")
    dev_workspace_name: str = "Development"

    # LLM provider (used from Phase 1)
    nvidia_api_key: SecretStr | None = None

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    """Return process-wide settings. Required values come from the environment."""
    return Settings()
