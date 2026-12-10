"""A thin wrapper that lets the agent speak one dialect to every provider.

Bella passes neutral generation settings (``temperature``, ``max_tokens`` and
``cache_key``). Providers name some of them differently: Gemini wants
``max_output_tokens``, and OpenAI (and Azure OpenAI) want ``max_completion_tokens``, which
their newer reasoning models require. Some providers no longer take a setting at all: the
Anthropic Messages API removed sampling parameters (``temperature``, ``top_p``, ``top_k``
return a 400 on current models, and the SDK no longer accepts them), so they are dropped
there. The adapter translates on the way in; everything else passes straight through.

Prompt caching
--------------
``cache_key`` marks a call whose prompt prefix will be sent again soon: an agent step,
whose next step re-sends the same tools, system prompt and conversation plus a little
more. Calls without it (one-off planning, reviews, follow-up suggestions) are not marked,
because a cache write that is never read costs more than no cache at all on Anthropic.

What each provider gets for a marked call:

- Anthropic: automatic caching, a top-level ``cache_control``. The provider places the
  breakpoint on the last cacheable block and moves it forward as the conversation grows,
  so every step reads the previous step's prefix and writes only what is new.
- OpenAI and Azure OpenAI: caching is automatic; ``prompt_cache_key`` routes the calls of
  one conversation to the same cache.
- Gemini: implicit caching is automatic and has no request parameter (explicit caches are
  not available on Gemini 4 models); the key is dropped. Hits depend on the prefix being
  identical, which the agent keeps so.
- NVIDIA NIM (hosted): caching is not documented, but the hosted API caches prompt
  prefixes on its own and reports them as ``prompt_tokens_details.cached_tokens``
  (observed 2026-12-10). It takes no parameter, so the key is dropped.
"""

import hashlib
from dataclasses import dataclass
from typing import Any, Literal

from haystack import component
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.core.llm_settings import Provider

CACHE_KEY = "cache_key"
"""Neutral generation setting: identifies a conversation whose prefix is worth caching."""

_RENAMES: dict[Provider, dict[str, str]] = {
    Provider.GEMINI: {"max_tokens": "max_output_tokens"},
    Provider.OPENAI: {"max_tokens": "max_completion_tokens"},
    Provider.AZURE_OPENAI: {"max_tokens": "max_completion_tokens"},
}
_UNSUPPORTED: dict[Provider, frozenset[str]] = {
    Provider.ANTHROPIC: frozenset({"temperature", "top_p", "top_k"}),
}


@dataclass(frozen=True, slots=True)
class PromptCaching:
    enabled: bool = True
    anthropic_ttl: Literal["5m", "1h"] = "5m"
    """Anthropic cache lifetime. 5 minutes suits the steps of one answer; 1 hour also
    keeps the conversation warm between questions, at a higher write price (2x, not
    1.25x of input)."""


def cache_key(scope: str) -> str:
    """A stable, opaque cache key for ``scope`` (e.g. a conversation id).

    Hashed so that providers see no internal identifier; short enough for any provider.
    """
    return "bella-" + hashlib.sha256(scope.encode()).hexdigest()[:32]


def translate(
    provider: Provider,
    generation_kwargs: dict[str, Any] | None,
    caching: PromptCaching | None = None,
) -> dict[str, Any] | None:
    if not generation_kwargs:
        return generation_kwargs
    caching = caching or PromptCaching()
    renames = _RENAMES.get(provider, {})
    dropped = _UNSUPPORTED.get(provider, frozenset()) | {CACHE_KEY}
    translated = {
        renames.get(key, key): value
        for key, value in generation_kwargs.items()
        if key not in dropped
    }
    key = generation_kwargs.get(CACHE_KEY)
    if key and caching.enabled:
        translated.update(_cache_parameters(provider, str(key), caching))
    return translated


def _cache_parameters(provider: Provider, key: str, caching: PromptCaching) -> dict[str, Any]:
    match provider:
        case Provider.ANTHROPIC:
            control: dict[str, str] = {"type": "ephemeral"}
            if caching.anthropic_ttl != "5m":
                control["ttl"] = caching.anthropic_ttl
            return {"cache_control": control}
        case Provider.OPENAI | Provider.AZURE_OPENAI:
            return {"prompt_cache_key": key}
        case Provider.GEMINI | Provider.NVIDIA:
            return {}


@component
class ProviderAdapter:
    def __init__(
        self,
        generator: ChatGenerator,
        provider: Provider,
        model: str,
        caching: PromptCaching | None = None,
    ) -> None:
        self.generator = generator
        self.provider = provider
        self.model = model
        self.caching = caching or PromptCaching()

    def warm_up(self) -> None:
        if hasattr(self.generator, "warm_up"):
            self.generator.warm_up()

    async def close_async(self) -> None:
        close = getattr(self.generator, "close_async", None)
        if close is not None:
            await close()

    @component.output_types(replies=list[ChatMessage], meta=dict[str, Any])
    def run(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, Any]:
        # Real generators take tools and streaming_callback; the protocol omits them.
        result: dict[str, Any] = self.generator.run(  # type: ignore[call-arg]
            messages=messages,
            generation_kwargs=translate(self.provider, generation_kwargs, self.caching),
            tools=tools,
            streaming_callback=streaming_callback,
        )
        return result

    @component.output_types(replies=list[ChatMessage], meta=dict[str, Any])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self.generator.run_async(  # type: ignore[attr-defined]
            messages=messages,
            generation_kwargs=translate(self.provider, generation_kwargs, self.caching),
            tools=tools,
            streaming_callback=streaming_callback,
        )
        return result
