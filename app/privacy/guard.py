"""The privacy choke point: a chat generator wrapper that masks personal data.

Haystack's Agent sends everything through its chat generator: the system prompt, the
user's messages, the conversation history, tool calls and tool results. Wrapping the
generator therefore covers every path to the model. Outgoing messages are masked; the
reply (its text and its tool-call arguments) is unmasked before the Agent sees it, so
tools run on real values and the user reads real values, while the model only ever sees
placeholders.

If masking fails, the call fails: nothing is sent unmasked (fail closed).
"""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import anyio
from haystack import component
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import (
    ChatMessage,
    ChatRole,
    ReasoningContent,
    TextContent,
    ToolCall,
    ToolCallResult,
)

from app.core.errors import ServiceUnavailableError
from app.privacy.stream import ChunkCallback, StreamUnmasker
from app.privacy.vault import PrivacyVault


class PrivacyError(ServiceUnavailableError):
    code = "privacy_unavailable"


_FAILED = "Personal data could not be protected, so nothing was sent to the AI model."


@component
class PrivacyGuard:
    def __init__(
        self,
        generator: ChatGenerator,
        vault: PrivacyVault,
        notify: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """``notify`` runs after each masking pass (to report progress to the user)."""
        self._generator = generator
        self.vault = vault
        self._notify = notify

    def warm_up(self) -> None:
        if hasattr(self._generator, "warm_up"):
            self._generator.warm_up()

    async def warm_up_async(self) -> None:
        if hasattr(self._generator, "warm_up_async"):
            await self._generator.warm_up_async()
        else:
            self.warm_up()

    @component.output_types(replies=list[ChatMessage], meta=dict[str, Any])
    def run(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: ChunkCallback | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError("PrivacyGuard is async-only; use run_async.")

    @component.output_types(replies=list[ChatMessage], meta=dict[str, Any])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: ChunkCallback | None = None,
    ) -> dict[str, Any]:
        masked = await self.mask_messages(messages)
        if self._notify is not None:
            await self._notify()
        unmasker = StreamUnmasker(self.vault, streaming_callback) if streaming_callback else None
        result = await self._generator.run_async(  # type: ignore[attr-defined]
            messages=masked,
            generation_kwargs=generation_kwargs,
            tools=tools,
            streaming_callback=unmasker.on_chunk if unmasker else None,
        )
        if unmasker:
            await unmasker.flush()
        replies = [self._unmask_message(reply) for reply in result.get("replies", [])]
        return {"replies": replies, "meta": dict(result.get("meta", {}))}

    async def mask_messages(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        try:
            return await anyio.to_thread.run_sync(
                lambda: [self._mask_message(message) for message in messages]
            )
        except Exception as exc:
            raise PrivacyError(_FAILED) from exc

    def _mask_message(self, message: ChatMessage) -> ChatMessage:
        if message.is_from(ChatRole.SYSTEM):
            # Bella's own instructions: fixed text, no user data. Masking it would turn
            # "Bella" into a placeholder and hide the assistant's own name from the model.
            return message
        return replace(message, _content=[self._mask_part(part) for part in message._content])

    def _mask_part(self, part: Any) -> Any:
        vault = self.vault
        if isinstance(part, TextContent):
            return TextContent(vault.mask(part.text))
        if isinstance(part, ToolCall):
            return replace(part, arguments=vault.mask_value(part.arguments))
        if isinstance(part, ToolCallResult):
            result = part.result
            if isinstance(result, str):
                result = vault.mask(result)
            else:
                result = [self._mask_part(item) for item in result]
            return replace(part, result=result, origin=self._mask_part(part.origin))
        if isinstance(part, ReasoningContent):
            return replace(part, reasoning_text=vault.mask(part.reasoning_text))
        return part  # images and other parts carry no text

    def _unmask_message(self, message: ChatMessage) -> ChatMessage:
        vault = self.vault
        parts: list[Any] = []
        for part in message._content:
            if isinstance(part, TextContent):
                part = TextContent(vault.unmask(part.text))
            elif isinstance(part, ToolCall):
                part = replace(part, arguments=vault.unmask_value(part.arguments))
            elif isinstance(part, ReasoningContent):
                part = replace(part, reasoning_text=vault.unmask(part.reasoning_text))
            parts.append(part)
        return replace(message, _content=parts)


def privacy_error_in(exc: BaseException) -> PrivacyError | None:
    """The PrivacyError behind ``exc``, if any (the Agent wraps component errors)."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, PrivacyError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None
