"""The chat model, built from settings: NVIDIA NIM primary model with optional fallback."""

from haystack.components.generators.chat import FallbackChatGenerator
from haystack.components.generators.chat.types import ChatGenerator
from haystack.utils import Secret
from haystack_integrations.components.generators.nvidia import NvidiaChatGenerator

from app.core.config import Settings


def build_chat_generator(settings: Settings) -> ChatGenerator | None:
    """Return the configured generator, or None when no API key is set.

    With a fallback model, every LLM call that raises (rate limit, outage, timeout after
    retries) is retried once on the fallback model.
    """
    if settings.nvidia_api_key is None:
        return None
    api_key = Secret.from_token(settings.nvidia_api_key.get_secret_value())

    def nvidia(model: str) -> NvidiaChatGenerator:
        return NvidiaChatGenerator(
            api_key=api_key,
            model=model,
            api_base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
        )

    primary = nvidia(settings.llm_model)
    if not settings.llm_fallback_model:
        return primary
    return FallbackChatGenerator(chat_generators=[primary, nvidia(settings.llm_fallback_model)])
