"""Language model settings: which provider and model does each job, and the credentials.

Jobs:
- main (``llm_*``): answers questions.
- fallback (``llm_fallback_*``): takes over when the main model fails.
- follow-ups (``llm_follow_ups_*``): suggests next questions; defaults to the main job.
- deep (``llm_deep_*``): deep analysis; defaults to the main job.
- review (``llm_review_*``): reviews deep analysis drafts; defaults to the deep job. A model
  from another family is a more independent reviewer: it does not share the answering
  model's blind spots.

Each job names a provider and a model; credentials are per provider, from the
environment (``.env``). A job that is set explicitly but whose provider has no
credentials stops the app at start-up with a message naming the missing variables.
Unset, the main job is simply "not configured" (local development without a key) and
the fallback is skipped.
"""

from enum import StrEnum
from typing import Literal, Self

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
    cached_input_per_million: float | None = Field(default=None, ge=0)
    """Prompt tokens read from the provider's cache (e.g. 0.1x input on Anthropic and
    OpenAI). Unset: the input price, so an estimate never comes out below the bill."""
    cache_write_per_million: float | None = Field(default=None, ge=0)
    """Prompt tokens written to the cache, where the provider charges for writes (e.g.
    1.25x input on Anthropic with a 5-minute lifetime). Unset: the input price."""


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
    llm_review_provider: Provider | None = None
    """Deep analysis review; None: the deep job's provider."""
    llm_review_model: str | None = None
    """None: the deep job's model."""

    # Generation (translated per provider: Gemini calls max_tokens max_output_tokens)
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    llm_max_tokens: int = Field(default=8192, ge=1)
    """Output per model call. Thinking models count their reasoning in it, so leave room:
    an answer cut off by it is asked for once more with twice the room (see
    AgentService._run). Only what is generated is billed."""
    llm_timeout_s: float = Field(default=120.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)

    # Prompt caching (see app.agent.llm.adapter for what each provider gets)
    llm_prompt_caching: bool = True
    llm_anthropic_cache_ttl: Literal["5m", "1h"] = "5m"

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
        "llm_review_provider",
        "llm_review_model",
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
            ("llm_review_provider", self.llm_review_provider),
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
            ("REVIEW", self.llm_review_provider, self.llm_review_model),
        ):
            # The review job defaults to the deep job's provider, the others to the main's.
            default = self.deep_job[0] if job == "REVIEW" else self.llm_provider
            if provider not in (None, default) and model is None:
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
    def review_job(self) -> tuple[Provider, str]:
        provider, model = self.deep_job
        return (self.llm_review_provider or provider, self.llm_review_model or model)

    @property
    def follow_ups_job(self) -> tuple[Provider, str]:
        return (
            self.llm_follow_ups_provider or self.llm_provider,
            self.llm_follow_ups_model or self.llm_model,
        )
