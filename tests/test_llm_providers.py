"""Choosing providers and models per job, from settings (no network calls)."""

from typing import Any

import pytest
from haystack import component
from haystack.components.generators.chat import (
    AzureOpenAIChatGenerator,
    FallbackChatGenerator,
    OpenAIChatGenerator,
)
from haystack.dataclasses import ChatMessage
from haystack_integrations.components.generators.anthropic import AnthropicChatGenerator
from haystack_integrations.components.generators.google_genai import GoogleGenAIChatGenerator
from haystack_integrations.components.generators.nvidia import NvidiaChatGenerator
from pydantic import ValidationError

from app.agent.llm import (
    ProviderAdapter,
    build_chat_generator,
    build_follow_ups_generator,
    build_review_generator,
)
from app.agent.llm.adapter import CACHE_KEY, PromptCaching, cache_key, translate
from app.core.config import Environment, Settings
from app.core.llm_settings import Provider

pytestmark = pytest.mark.anyio


def _settings(**values: Any) -> Settings:
    required = {
        "database_url": "postgresql+asyncpg://bella:bella@localhost:5432/bella_test",
        "redis_url": "redis://localhost:6379/1",
        "storage_access_key": "test",
        "storage_secret_key": "test",
    }
    return Settings(_env_file=None, environment=Environment.TEST, **required, **values)  # type: ignore[arg-type]


def test_explicit_provider_without_its_key_fails_at_start_up() -> None:
    with pytest.raises(
        ValidationError, match="BELLA_LLM_PROVIDER=gemini needs BELLA_GEMINI_API_KEY"
    ):
        _settings(llm_provider="gemini")
    with pytest.raises(ValidationError, match="BELLA_AZURE_OPENAI_ENDPOINT"):
        _settings(llm_fallback_provider="azure_openai", azure_openai_api_key="k")


def test_default_provider_without_a_key_is_just_not_configured() -> None:
    settings = _settings(nvidia_api_key="  ")  # blank in .env means unset
    assert settings.nvidia_api_key is None
    assert settings.llm_configured is False
    assert build_chat_generator(settings) is None


def test_follow_ups_on_another_provider_need_their_own_model() -> None:
    with pytest.raises(ValidationError, match="BELLA_LLM_FOLLOW_UPS_MODEL"):
        _settings(nvidia_api_key="n", gemini_api_key="g", llm_follow_ups_provider="gemini")


@pytest.mark.parametrize(
    ("provider", "keys", "expected"),
    [
        (Provider.NVIDIA, {"nvidia_api_key": "k"}, NvidiaChatGenerator),
        (Provider.OPENAI, {"openai_api_key": "k"}, OpenAIChatGenerator),
        (
            Provider.AZURE_OPENAI,
            {"azure_openai_api_key": "k", "azure_openai_endpoint": "https://r.openai.azure.com"},
            AzureOpenAIChatGenerator,
        ),
        (Provider.GEMINI, {"gemini_api_key": "k"}, GoogleGenAIChatGenerator),
        (Provider.ANTHROPIC, {"anthropic_api_key": "k"}, AnthropicChatGenerator),
    ],
)
def test_each_provider_builds_its_generator(
    provider: Provider, keys: dict[str, str], expected: type
) -> None:
    settings = _settings(
        llm_provider=provider, llm_model="some-model", llm_fallback_model=None, **keys
    )

    generator = build_chat_generator(settings)

    assert isinstance(generator, ProviderAdapter)
    assert (generator.provider, generator.model) == (provider, "some-model")
    assert isinstance(generator.generator, expected)
    if provider is Provider.AZURE_OPENAI:
        # Azure models are deployment names.
        assert getattr(generator.generator, "azure_deployment", None) == "some-model"


def test_fallback_can_be_on_another_provider() -> None:
    settings = _settings(
        llm_provider="gemini",
        llm_model="gemini-model",
        gemini_api_key="g",
        llm_fallback_provider="nvidia",
        llm_fallback_model="nvidia-model",
        nvidia_api_key="n",
    )

    generator = build_chat_generator(settings)

    assert isinstance(generator, FallbackChatGenerator)
    jobs = [(g.provider, g.model) for g in generator.chat_generators]  # type: ignore[attr-defined]
    assert jobs == [(Provider.GEMINI, "gemini-model"), (Provider.NVIDIA, "nvidia-model")]


def test_fallback_without_credentials_is_skipped() -> None:
    # The default fallback is NVIDIA; with only a Gemini key it is left out, not an error.
    settings = _settings(llm_provider="gemini", llm_model="gemini-model", gemini_api_key="g")
    assert isinstance(build_chat_generator(settings), ProviderAdapter)


def test_follow_ups_use_the_main_generator_unless_configured() -> None:
    main_only = _settings(nvidia_api_key="n")
    assert build_follow_ups_generator(main_only) is None
    own = _settings(
        nvidia_api_key="n",
        gemini_api_key="g",
        llm_follow_ups_provider="gemini",
        llm_follow_ups_model="fast",
    )
    generator = build_follow_ups_generator(own)
    assert isinstance(generator, ProviderAdapter)
    assert (generator.provider, generator.model) == (Provider.GEMINI, "fast")


def test_the_reviewer_is_the_deep_model_unless_configured() -> None:
    assert build_review_generator(_settings(nvidia_api_key="n")) is None
    # Another model on the same provider needs no other settings.
    same_provider = _settings(nvidia_api_key="n", llm_review_model="reviewer")
    generator = build_review_generator(same_provider)
    assert isinstance(generator, ProviderAdapter)
    assert (generator.provider, generator.model) == (Provider.NVIDIA, "reviewer")
    # The default follows the deep job, not the main one.
    deep = _settings(
        nvidia_api_key="n",
        anthropic_api_key="a",
        llm_deep_provider="anthropic",
        llm_deep_model="deep",
    )
    assert deep.review_job == (Provider.ANTHROPIC, "deep")
    assert build_review_generator(deep) is None


def test_a_reviewer_on_another_provider_needs_its_model_and_key() -> None:
    with pytest.raises(ValidationError, match="BELLA_LLM_REVIEW_MODEL"):
        _settings(nvidia_api_key="n", gemini_api_key="g", llm_review_provider="gemini")
    with pytest.raises(ValidationError, match="BELLA_LLM_REVIEW_PROVIDER=gemini needs"):
        _settings(nvidia_api_key="n", llm_review_provider="gemini", llm_review_model="r")


def test_generation_settings_are_translated_per_provider() -> None:
    neutral = {"temperature": 0.1, "max_tokens": 4096}
    assert translate(Provider.GEMINI, neutral) == {"temperature": 0.1, "max_output_tokens": 4096}
    assert translate(Provider.OPENAI, neutral) == {
        "temperature": 0.1,
        "max_completion_tokens": 4096,
    }
    assert translate(Provider.AZURE_OPENAI, neutral) == {
        "temperature": 0.1,
        "max_completion_tokens": 4096,
    }
    # The Anthropic Messages API no longer takes sampling parameters (a 400 if sent).
    assert translate(Provider.ANTHROPIC, neutral) == {"max_tokens": 4096}
    assert translate(Provider.NVIDIA, neutral) == neutral
    assert translate(Provider.GEMINI, None) is None


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        (Provider.ANTHROPIC, {"cache_control": {"type": "ephemeral"}}),
        (Provider.OPENAI, {"prompt_cache_key": "bella-k"}),
        (Provider.AZURE_OPENAI, {"prompt_cache_key": "bella-k"}),
        (Provider.GEMINI, {}),  # implicit caching: nothing to send
        (Provider.NVIDIA, {}),  # no documented caching
    ],
)
def test_the_cache_key_becomes_each_providers_own_caching_parameter(
    provider: Provider, expected: dict[str, Any]
) -> None:
    translated = translate(provider, {"max_tokens": 9, CACHE_KEY: "bella-k"})

    assert translated is not None
    assert {k: v for k, v in translated.items() if "max" not in k} == expected


def test_anthropic_cache_lifetime_is_configurable() -> None:
    hour = PromptCaching(anthropic_ttl="1h")

    translated = translate(Provider.ANTHROPIC, {CACHE_KEY: "k"}, hour)

    assert translated == {"cache_control": {"type": "ephemeral", "ttl": "1h"}}


@pytest.mark.parametrize("provider", list(Provider))
def test_no_caching_parameter_without_a_key_or_when_disabled(provider: Provider) -> None:
    plain = translate(provider, {"max_tokens": 9})
    off = translate(provider, {"max_tokens": 9, CACHE_KEY: "k"}, PromptCaching(enabled=False))
    assert off == plain


def test_cache_keys_are_stable_opaque_and_short() -> None:
    conversation = "6f1c2c1e-6f1c-4c1e-9f1c-2c1e6f1c2c1e"

    assert cache_key(conversation) == cache_key(conversation)
    assert cache_key(conversation) != cache_key("another")
    assert conversation not in cache_key(conversation)
    assert len(cache_key(conversation)) <= 64


@component
class _Recorder:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] | None = None

    @component.output_types(replies=list[ChatMessage])
    def run(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @component.output_types(replies=list[ChatMessage])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, Any]:
        self.kwargs = generation_kwargs
        return {"replies": [ChatMessage.from_assistant("ok")]}


async def test_adapter_passes_translated_settings_to_the_provider() -> None:
    inner = _Recorder()
    adapter = ProviderAdapter(inner, Provider.GEMINI, "m")

    result = await adapter.run_async(
        messages=[ChatMessage.from_user("hi")], generation_kwargs={"max_tokens": 50}
    )

    assert inner.kwargs == {"max_output_tokens": 50}
    assert result["replies"][0].text == "ok"
