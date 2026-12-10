"""The language models Bella uses, per job, from any supported provider.

See app.core.llm_settings for the jobs and their settings. Every generator is wrapped in
a ProviderAdapter (generation settings translated per provider); the main job gets the
fallback behind it when one is configured, even on another provider.
"""

import structlog
from haystack.components.generators.chat import FallbackChatGenerator
from haystack.components.generators.chat.types import ChatGenerator

from app.agent.llm.adapter import PromptCaching, ProviderAdapter
from app.agent.llm.providers import create_generator
from app.core.llm_settings import LLMSettings, Provider

logger = structlog.get_logger(__name__)

__all__ = [
    "ProviderAdapter",
    "build_chat_generator",
    "build_deep_generator",
    "build_follow_ups_generator",
    "build_review_generator",
]


def _adapted(provider: Provider, model: str, settings: LLMSettings) -> ProviderAdapter:
    caching = PromptCaching(
        enabled=settings.llm_prompt_caching, anthropic_ttl=settings.llm_anthropic_cache_ttl
    )
    return ProviderAdapter(create_generator(provider, model, settings), provider, model, caching)


def build_chat_generator(settings: LLMSettings) -> ChatGenerator | None:
    """The main job, with its fallback; None when the main provider has no credentials.

    With a fallback, every call that fails (rate limit, outage, timeout after retries)
    is retried once on the fallback model.
    """
    if not settings.llm_configured:
        return None
    primary = _adapted(settings.llm_provider, settings.llm_model, settings)
    provider, model = settings.llm_fallback_provider, settings.llm_fallback_model
    if not model or (provider, model) == (settings.llm_provider, settings.llm_model):
        return primary
    if not settings.has_credentials(provider):
        logger.warning("llm_fallback_skipped", provider=provider.value, reason="no credentials")
        return primary
    return FallbackChatGenerator(chat_generators=[primary, _adapted(provider, model, settings)])


def build_follow_ups_generator(settings: LLMSettings) -> ChatGenerator | None:
    """The follow-up suggestions job, when it differs from the main job's model.

    None means "use the main generator" (the default), or that its provider has no
    credentials.
    """
    provider, model = settings.follow_ups_job
    if (provider, model) == (settings.llm_provider, settings.llm_model):
        return None
    if not settings.has_credentials(provider):
        return None
    return _adapted(provider, model, settings)


def build_deep_generator(settings: LLMSettings) -> ChatGenerator | None:
    """The deep analysis job, with the main job's fallback, when it differs from the main
    model; None means "use the main generator" (the default)."""
    provider, model = settings.deep_job
    if (provider, model) == (settings.llm_provider, settings.llm_model):
        return None
    if not settings.has_credentials(provider):
        return None
    deep = settings.model_copy(update={"llm_provider": provider, "llm_model": model})
    return build_chat_generator(deep)


def build_review_generator(settings: LLMSettings) -> ChatGenerator | None:
    """The deep analysis reviewer, when it differs from the deep model; None means "review
    with the deep generator" (the default), or that its provider has no credentials.

    No fallback: a review that fails leaves the draft as it is.
    """
    provider, model = settings.review_job
    if (provider, model) == settings.deep_job:
        return None
    if not settings.has_credentials(provider):
        logger.warning("llm_reviewer_skipped", provider=provider.value, reason="no credentials")
        return None
    return _adapted(provider, model, settings)
