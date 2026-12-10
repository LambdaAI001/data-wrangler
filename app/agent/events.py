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
class TableSavedEvent:
    """A table kept for later questions in the conversation (``save_table``)."""

    call_id: str
    table_id: uuid.UUID
    name: str
    variable: str
    """What later answers call it, e.g. ``df_sales_clean``."""
    rows: int
    columns: int
    personal_data: list[str]
    """Personal data types found in its columns (masked in later answers)."""


@dataclass(frozen=True, slots=True)
class AnswerDeltaEvent:
    """More text of the draft answer (coalesced; not one event per token)."""

    text: str


@dataclass(frozen=True, slots=True)
class AnswerResetEvent:
    """The draft streamed so far is not the final answer; clients clear it."""


@dataclass(frozen=True, slots=True)
class NoteEvent:
    """What the model said it would do before a tool step (narration, never the answer)."""

    text: str


@dataclass(frozen=True, slots=True)
class PrivacyEvent:
    """Personal data masked so far in this answer: distinct values by entity type."""

    counts: dict[str, int]


@dataclass(frozen=True, slots=True)
class PlanEvent:
    """Deep analysis: the plan the agent will follow."""

    steps: list[str]


@dataclass(frozen=True, slots=True)
class ReviewEvent:
    """Deep analysis: the self-review of the draft, and whether the answer was revised."""

    ok: bool
    issues: list[str]
    revised: bool


AgentEvent = (
    ToolCallEvent
    | ToolResultEvent
    | ArtifactEvent
    | TableSavedEvent
    | AnswerDeltaEvent
    | AnswerResetEvent
    | NoteEvent
    | PrivacyEvent
    | PlanEvent
    | ReviewEvent
)
EmitEvent = Callable[[AgentEvent], Awaitable[None]]


async def discard_event(_: AgentEvent) -> None:
    """An emitter for callers that do not stream."""
