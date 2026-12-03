"""One Haystack chat generator per provider, built from Bella's settings.

Each provider's SDK is imported only when that provider is used, so a deployment that
runs on Gemini never loads the Anthropic client, and the reverse.
"""

from haystack.components.generators.chat.types import ChatGenerator
from haystack.utils import Secret
from pydantic import SecretStr

from app.core.llm_settings import LLMSettings, Provider


def create_generator(provider: Provider, model: str, settings: LLMSettings) -> ChatGenerator:
    """The provider's chat generator for ``model``; credentials must be present."""
    timeout, retries = settings.llm_timeout_s, settings.llm_max_retries
    match provider:
        case Provider.NVIDIA:
            from haystack_integrations.components.generators.nvidia import NvidiaChatGenerator

            return NvidiaChatGenerator(
                api_key=_secret(settings.nvidia_api_key),
                model=model,
                api_base_url=settings.llm_base_url,
                timeout=timeout,
                max_retries=retries,
            )
        case Provider.OPENAI:
            from haystack.components.generators.chat import OpenAIChatGenerator

            return OpenAIChatGenerator(
                api_key=_secret(settings.openai_api_key),
                model=model,
                api_base_url=settings.openai_base_url,
                timeout=timeout,
                max_retries=retries,
            )
        case Provider.AZURE_OPENAI:
            from haystack.components.generators.chat import AzureOpenAIChatGenerator

            return AzureOpenAIChatGenerator(
                azure_endpoint=settings.azure_openai_endpoint,
                api_version=settings.azure_openai_api_version,
                azure_deployment=model,
                api_key=_secret(settings.azure_openai_api_key),
                timeout=timeout,
                max_retries=retries,
            )
        case Provider.GEMINI:
            from haystack_integrations.components.generators.google_genai import (
                GoogleGenAIChatGenerator,
            )

            return GoogleGenAIChatGenerator(
                api_key=_secret(settings.gemini_api_key),
                model=model,
                timeout=timeout,
                max_retries=retries,
            )
        case Provider.ANTHROPIC:
            from haystack_integrations.components.generators.anthropic import (
                AnthropicChatGenerator,
            )

            return AnthropicChatGenerator(
                api_key=_secret(settings.anthropic_api_key),
                model=model,
                timeout=timeout,
                max_retries=retries,
            )


def _secret(value: SecretStr | None) -> Secret:
    if value is None:  # guarded by LLMSettings.has_credentials before any call
        raise ValueError("missing API key")
    return Secret.from_token(value.get_secret_value())
