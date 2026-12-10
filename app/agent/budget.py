"""Keeps the prompt of a long answer within a budget, without defeating the prompt cache.

Every agent step re-sends the whole conversation so far, and tool outputs dominate it.
Shortening old outputs at every step would keep the prompt small but change its prefix
at every step, and a changed prefix is a cache miss: the provider bills the whole prompt
again (and, for Anthropic, writes it to the cache at a premium). So the budget works in
jumps (hysteresis):

- below ``high_tokens`` nothing changes;
- past it, the oldest tool outputs are shortened until the prompt is under
  ``low_tokens``; the most recent ones are kept whole, since the model is working on them;
- an output once shortened is always sent shortened the same way, so the prompt's prefix
  stays byte-identical, and cached, until the next jump.

One jump costs one cache miss and buys room for many more steps. Only what is sent to
the model changes: the Agent's own messages, the trace kept on the answer and the figure
check all keep the full outputs.

Token counts are estimated from characters, calibrated after every call against the
prompt tokens the provider reports, so the estimate follows the model's tokenizer, the
data's language and the tool schemas sent with every step.
"""

import json
import math
from dataclasses import replace
from typing import Any

import structlog
from haystack import component
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import (
    ChatMessage,
    ReasoningContent,
    TextContent,
    ToolCall,
    ToolCallResult,
)

from app.agent.usage import TokenUsage
from app.privacy.stream import ChunkCallback

logger = structlog.get_logger(__name__)

# A first guess for English text and code, before any call has been measured. On the low
# side, so the first estimate errs towards more tokens.
_INITIAL_CHARS_PER_TOKEN = 3.5
_KEEP_HEAD_CHARS = 1_200
_KEEP_TAIL_CHARS = 400


def shortened(text: str) -> str:
    """``text`` with its middle removed, said in words the model can act on.

    A pure function of ``text``: the same output is always shortened to the same bytes.
    """
    removed = len(text) - _KEEP_HEAD_CHARS - _KEEP_TAIL_CHARS
    if removed <= 0:
        return text
    return (
        f"{text[:_KEEP_HEAD_CHARS]}\n[... {removed:,} characters of this earlier output were "
        "removed to keep the conversation short. Print what you need again if you rely "
        f"on it.]\n{text[-_KEEP_TAIL_CHARS:]}"
    )


@component
class ContextBudget:
    def __init__(
        self,
        generator: ChatGenerator,
        *,
        high_tokens: int,
        low_tokens: int,
        keep_recent: int = 2,
    ) -> None:
        """``keep_recent`` tool outputs, the latest, are never shortened."""
        if not 0 < low_tokens < high_tokens:
            raise ValueError("The budget needs 0 < low_tokens < high_tokens.")
        self._generator = generator
        self._high = high_tokens
        self._low = low_tokens
        self._keep_recent = keep_recent
        self._shortened: set[str] = set()
        """Tool call ids whose output is sent shortened (for the rest of the answer)."""
        self._chars_per_token = _INITIAL_CHARS_PER_TOKEN
        self.jumps = 0
        """How many times outputs were shortened (each one a cache miss)."""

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
        raise NotImplementedError("ContextBudget is async-only; use run_async.")

    @component.output_types(replies=list[ChatMessage], meta=dict[str, Any])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: ChunkCallback | None = None,
    ) -> dict[str, Any]:
        sent = self.fit(messages)
        result: dict[str, Any] = await self._generator.run_async(  # type: ignore[attr-defined]
            messages=sent,
            generation_kwargs=generation_kwargs,
            tools=tools,
            streaming_callback=streaming_callback,
        )
        self._calibrate(sent, TokenUsage.of_replies(result.get("replies", [])))
        return result

    def fit(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        """The messages to send: within budget, shortened as before plus any new jump."""
        if self._estimate(self._apply(messages)) > self._high:
            self._jump(messages)
        return self._apply(messages)

    def _jump(self, messages: list[ChatMessage]) -> None:
        results = _tool_results(messages)
        older = results[: max(len(results) - self._keep_recent, 0)]
        candidates = [
            result.origin.id
            for result in older
            if result.origin.id is not None
            and result.origin.id not in self._shortened
            and isinstance(result.result, str)
            and shortened(result.result) != result.result
        ]
        before = self._estimate(self._apply(messages))
        for call_id in candidates:  # oldest first
            self._shortened.add(call_id)
            if self._estimate(self._apply(messages)) <= self._low:
                break
        after = self._estimate(self._apply(messages))
        if after < before:
            self.jumps += 1
            logger.info(
                "agent_context_shortened",
                estimated_tokens_before=before,
                estimated_tokens_after=after,
                shortened_outputs=len(self._shortened),
            )

    def _apply(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        return [self._shorten(message) for message in messages]

    def _shorten(self, message: ChatMessage) -> ChatMessage:
        result = message.tool_call_result
        if result is None or result.origin.id not in self._shortened:
            return message
        if not isinstance(result.result, str):
            return message
        parts = [
            replace(part, result=shortened(part.result))
            if isinstance(part, ToolCallResult) and isinstance(part.result, str)
            else part
            for part in message._content
        ]
        return replace(message, _content=parts)

    def _estimate(self, messages: list[ChatMessage]) -> int:
        return math.ceil(_chars(messages) / self._chars_per_token)

    def _calibrate(self, sent: list[ChatMessage], usage: TokenUsage) -> None:
        """Learn the provider's characters per token from what it billed for ``sent``.

        The prompt also holds the tool schemas, which the characters do not count: the
        ratio comes out a little low, and the estimate errs towards more tokens.
        """
        chars = _chars(sent)
        if usage.prompt_tokens > 0 and chars > 0:
            self._chars_per_token = chars / usage.prompt_tokens


def _tool_results(messages: list[ChatMessage]) -> list[ToolCallResult]:
    return [r for m in messages if (r := m.tool_call_result) is not None]


def _chars(messages: list[ChatMessage]) -> int:
    """Characters of everything a provider sends for ``messages``."""
    total = 0
    for message in messages:
        for part in message._content:
            if isinstance(part, TextContent):
                total += len(part.text)
            elif isinstance(part, ToolCallResult):
                # Sent with the call's id only: the call itself is counted where it was made.
                total += len(part.result) if isinstance(part.result, str) else 0
            elif isinstance(part, ToolCall):
                total += len(part.tool_name) + len(json.dumps(part.arguments, default=str))
            elif isinstance(part, ReasoningContent):
                total += len(part.reasoning_text)
    return total
