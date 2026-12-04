"""Language model settings: which provider and model does each job, and the credentials.

Jobs:
- main (``llm_*``): answers questions.
- fallback (``llm_fallback_*``): takes over when the main model fails.
- follow-ups (``llm_follow_ups_*``): suggests next questions; defaults to the main job.

Each job names a provider and a model; credentials are per provider, from the
environment (``.env``). A job that is set explicitly but whose provider has no
credentials stops the app at start-up with a message naming the missing variables.
Unset, the main job is simply "not configured" (local development without a key) and
the fallback is skipped.
"""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings


class Provider(StrEnum):
    NVIDIA = "nvidia"
    OPENAI = "openai"
    AZURE_OPENAI = "azure_openai"
    GEMINI = "gemini"
    ANTHROPIC = "anthropic"


class ModelPrice(BaseModel):
    """USD per million tokens. Set from your provider's price list."""

    input_per_million: float = Field(ge=0)
    output_per_million: float = Field(ge=0)


# The environment variables each provider needs (all prefixed BELLA_ in .env).
_REQUIRED: dict[Provider, tuple[str, ...]] = {
    Provider.NVIDIA: ("nvidia_api_key",),
    Provider.OPENAI: ("openai_api_key",),
    Provider.AZURE_OPENAI: ("azure_openai_api_key", "azure_openai_endpoint"),
    Provider.GEMINI: ("gemini_api_key",),
    Provider.ANTHROPIC: ("anthropic_api_key",),
}

_KEYS = (
    "nvidia_api_key",
    "openai_api_key",
    "azure_openai_api_key",
    "gemini_api_key",
    "anthropic_api_key",
)


class LLMSettings(BaseSettings):
    # Jobs
    llm_provider: Provider = Provider.NVIDIA
    llm_model: str = "poolside/laguna-xs-2.1"
    llm_fallback_provider: Provider = Provider.NVIDIA
    llm_fallback_model: str | None = "minimaxai/minimax-m3.1-flash"
    llm_follow_ups_provider: Provider | None = None
    """None: the main job's provider."""
    llm_follow_ups_model: str | None = None
    """None: the main job's model."""
    llm_deep_provider: Provider | None = None
    """Deep analysis; None: the main job's provider."""
    llm_deep_model: str | None = None
    """None: the main job's model."""

    # Generation (translated per provider: Gemini calls max_tokens max_output_tokens)
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_max_tokens: int = Field(default=4096, ge=1)
    llm_timeout_s: float = Field(default=120.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)

    # Credentials, per provider
    nvidia_api_key: SecretStr | None = None
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    """The NVIDIA NIM endpoint (OpenAI-compatible)."""
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    """Optional: an OpenAI-compatible endpoint other than api.openai.com."""
    azure_openai_api_key: SecretStr | None = None
    azure_openai_endpoint: str | None = None
    """e.g. https://my-resource.openai.azure.com. Models are deployment names."""
    azure_openai_api_version: str = "2024-10-21"
    gemini_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    llm_prices: dict[str, ModelPrice] = Field(default_factory=dict)
    """Per-model prices for cost estimates, e.g. BELLA_LLM_PRICES='{"model/name":
    {"input_per_million": 2.0, "output_per_million": 6.0}}'. Unpriced models report no
    cost rather than a guessed one."""

    @field_validator(*_KEYS, mode="after")
    @classmethod
    def _blank_key_is_unset(cls, value: SecretStr | None) -> SecretStr | None:
        # `BELLA_GEMINI_API_KEY=` (as in .env.example) must read as "not configured".
        if value is None or not value.get_secret_value().strip():
            return None
        return value

    @field_validator(
        "llm_follow_ups_provider",
        "llm_follow_ups_model",
        "llm_deep_provider",
        "llm_deep_model",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # `BELLA_LLM_FOLLOW_UPS_PROVIDER=` means "use the main job", not an invalid provider.
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("azure_openai_endpoint", "openai_base_url", mode="after")
    @classmethod
    def _blank_url_is_unset(cls, value: str | None) -> str | None:
        return value.strip() or None if value else None

    @model_validator(mode="after")
    def _configured_jobs_have_credentials(self) -> Self:
        explicit = self.model_fields_set
        jobs = [
            ("llm_provider", self.llm_provider),
            ("llm_fallback_provider", self.llm_fallback_provider),
            ("llm_follow_ups_provider", self.llm_follow_ups_provider),
            ("llm_deep_provider", self.llm_deep_provider),
        ]
        for field, provider in jobs:
            if field in explicit and provider is not None and not self.has_credentials(provider):
                missing = ", ".join(
                    f"BELLA_{name.upper()}" for name in self.missing_credentials(provider)
                )
                raise ValueError(f"BELLA_{field.upper()}={provider.value} needs {missing}.")
        for job, provider, model in (
            ("FOLLOW_UPS", self.llm_follow_ups_provider, self.llm_follow_ups_model),
            ("DEEP", self.llm_deep_provider, self.llm_deep_model),
        ):
            if provider not in (None, self.llm_provider) and model is None:
                # The main model's name would mean nothing to another provider.
                raise ValueError(f"Set BELLA_LLM_{job}_MODEL for BELLA_LLM_{job}_PROVIDER.")
        return self

    def missing_credentials(self, provider: Provider) -> list[str]:
        return [name for name in _REQUIRED[provider] if getattr(self, name) is None]

    def has_credentials(self, provider: Provider) -> bool:
        return not self.missing_credentials(provider)

    @property
    def llm_configured(self) -> bool:
        """Whether the main job can run (its provider has credentials)."""
        return self.has_credentials(self.llm_provider)

    @property
    def deep_job(self) -> tuple[Provider, str]:
        return (self.llm_deep_provider or self.llm_provider, self.llm_deep_model or self.llm_model)

    @property
    def follow_ups_job(self) -> tuple[Provider, str]:
        return (
            self.llm_follow_ups_provider or self.llm_provider,
            self.llm_follow_ups_model or self.llm_model,
        )
