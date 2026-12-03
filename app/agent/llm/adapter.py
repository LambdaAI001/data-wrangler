"""A thin wrapper that lets the agent speak one dialect to every provider.

Bella passes neutral generation settings (``temperature``, ``max_tokens``). Providers
name some of them differently: Gemini wants ``max_output_tokens``, and OpenAI (and
Azure OpenAI) want ``max_completion_tokens``, which their newer reasoning models require.
The adapter translates on the way in; everything else passes straight through.
"""

from typing import Any

from haystack import component
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.core.llm_settings import Provider

_RENAMES: dict[Provider, dict[str, str]] = {
    Provider.GEMINI: {"max_tokens": "max_output_tokens"},
    Provider.OPENAI: {"max_tokens": "max_completion_tokens"},
    Provider.AZURE_OPENAI: {"max_tokens": "max_completion_tokens"},
}


def translate(
    provider: Provider, generation_kwargs: dict[str, Any] | None
) -> dict[str, Any] | None:
    if not generation_kwargs:
        return generation_kwargs
    renames = _RENAMES.get(provider, {})
    return {renames.get(key, key): value for key, value in generation_kwargs.items()}


@component
class ProviderAdapter:
    def __init__(self, generator: ChatGenerator, provider: Provider, model: str) -> None:
        self.generator = generator
        self.provider = provider
        self.model = model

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
            generation_kwargs=translate(self.provider, generation_kwargs),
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
            generation_kwargs=translate(self.provider, generation_kwargs),
            tools=tools,
            streaming_callback=streaming_callback,
        )
        return result
