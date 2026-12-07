"""A scripted chat generator that streams its replies like an OpenAI-compatible model."""

import inspect
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from haystack import component
from haystack.dataclasses import ChatMessage, StreamingChunk, ToolCallDelta, ToolCallResult
from haystack.dataclasses.chat_message import ToolCall

from app.agent.events import (
    AgentEvent,
    AnswerDeltaEvent,
    AnswerResetEvent,
    NoteEvent,
    ToolCallEvent,
    ToolResultEvent,
)


@dataclass(frozen=True, slots=True)
class FailsMidStream:
    """Stream ``text`` from ``model``, then raise ``error`` (a provider dying mid-answer)."""

    text: str
    error: Exception
    model: str = "test-model"


@component
class StreamingScriptedGenerator:
    """Replays scripted replies in order, streaming each through the callback first.

    Text is streamed in ``piece``-character chunks, then tool calls as one chunk each (as
    the NVIDIA models do), then a usage-only chunk. Without a callback it behaves like the
    plain scripted generator.
    """

    def __init__(self, replies: Sequence[ChatMessage | FailsMidStream], piece: int = 4) -> None:
        self._replies = list(replies)
        self._piece = piece
        self.calls: list[list[ChatMessage]] = []

    @component.output_types(replies=list[ChatMessage])
    def run(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, list[ChatMessage]]:
        raise NotImplementedError("the agent runs generators asynchronously")

    @component.output_types(replies=list[ChatMessage])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, list[ChatMessage]]:
        self.calls.append(list(messages))
        if not self._replies:
            raise AssertionError("the scripted generator ran out of replies")
        reply = self._replies.pop(0)

        async def send(chunk: StreamingChunk) -> None:
            if streaming_callback is not None:
                result = streaming_callback(chunk)
                if inspect.isawaitable(result):
                    await result

        if isinstance(reply, FailsMidStream):
            await send(StreamingChunk(content="", meta={"model": reply.model}))
            for text in self._pieces(reply.text):
                await send(StreamingChunk(content=text, index=0, meta={"model": reply.model}))
            raise reply.error

        model = reply.meta.get("model")
        await send(StreamingChunk(content="", meta={"model": model}))
        for text in self._pieces(reply.text or ""):
            await send(StreamingChunk(content=text, index=0, meta={"model": model}))
        for index, call in enumerate(reply.tool_calls):
            delta = ToolCallDelta(
                index=index,
                tool_name=call.tool_name,
                arguments=json.dumps(call.arguments),
                id=call.id,
            )
            await send(
                StreamingChunk(
                    content="",
                    index=index,
                    tool_calls=[delta],
                    start=True,
                    finish_reason="tool_calls",
                    meta={"model": model},
                )
            )
        await send(
            StreamingChunk(content="", meta={"model": model, "usage": reply.meta.get("usage")})
        )
        return {"replies": [reply]}

    def _pieces(self, text: str) -> list[str]:
        return [text[i : i + self._piece] for i in range(0, len(text), self._piece)]


# --- helpers for AnswerStream tests -------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Recorder:
    def __init__(self) -> None:
        self.events: list[AgentEvent] = []

    async def __call__(self, event: AgentEvent) -> None:
        self.events.append(event)


def text(content: str, model: str = "m") -> StreamingChunk:
    return StreamingChunk(content=content, index=0, meta={"model": model})


def tool_chunk(arguments: str = '{"code": "print(42)"}') -> StreamingChunk:
    delta = ToolCallDelta(index=0, tool_name="run_python", arguments=arguments, id="c1")
    return StreamingChunk(content="", index=0, tool_calls=[delta], start=True)


def result_chunk() -> StreamingChunk:
    origin = ToolCall(tool_name="run_python", arguments={}, id="c1")
    return StreamingChunk(
        content="",
        index=0,
        tool_call_result=ToolCallResult(result="42", origin=origin, error=False),
    )


def kinds(events: list[AgentEvent]) -> list[str]:
    names = {
        AnswerDeltaEvent: "delta",
        AnswerResetEvent: "reset",
        NoteEvent: "note",
        ToolCallEvent: "tool_call",
        ToolResultEvent: "tool_result",
    }
    return [names.get(type(e), type(e).__name__) for e in events]


def deltas(events: list[AgentEvent]) -> list[str]:
    return [e.text for e in events if isinstance(e, AnswerDeltaEvent)]


def drafts(events: list[AgentEvent]) -> list[str]:
    """The text of each draft: the deltas between resets (the last one is still open)."""
    out = [""]
    for event in events:
        if isinstance(event, AnswerDeltaEvent):
            out[-1] += event.text
        elif isinstance(event, AnswerResetEvent):
            out.append("")
    return out


# --- AnswerStream -------------------------------------------------------------------
