"""Events the agent emits while it works, for streaming to the client."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    call_id: str
    tool: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResultEvent:
    call_id: str
    tool: str
    output: str
    is_error: bool
    duration_ms: int


@dataclass(frozen=True, slots=True)
class ArtifactEvent:
    call_id: str
    artifact_id: uuid.UUID
    filename: str
    content_type: str


@dataclass(frozen=True, slots=True)
class AnswerDeltaEvent:
    """More text of the draft answer (coalesced; not one event per token)."""

    text: str


@dataclass(frozen=True, slots=True)
class AnswerResetEvent:
    """The draft streamed so far is not the final answer; clients clear it."""


@dataclass(frozen=True, slots=True)
class PrivacyEvent:
    """Personal data masked so far in this answer: distinct values by entity type."""

    counts: dict[str, int]


AgentEvent = (
    ToolCallEvent
    | ToolResultEvent
    | ArtifactEvent
    | AnswerDeltaEvent
    | AnswerResetEvent
    | PrivacyEvent
)
EmitEvent = Callable[[AgentEvent], Awaitable[None]]


async def discard_event(_: AgentEvent) -> None:
    """An emitter for callers that do not stream."""
