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

from app.agent.llm import ProviderAdapter, build_chat_generator, build_follow_ups_generator
from app.agent.llm.adapter import translate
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
    assert translate(Provider.ANTHROPIC, neutral) == neutral
    assert translate(Provider.NVIDIA, neutral) == neutral
    assert translate(Provider.GEMINI, None) is None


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
