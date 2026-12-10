"""Checkpoints: an answer that survives its worker.

A worker can stop mid-answer: a deploy (shutdown after a grace period), a crash, a lost
lease. Without checkpoints the answer is lost and the user asks again, paying for every
step twice. With them, the job is retried on another worker and the answer carries on
from its last completed step.

After every tool step the agent's state is saved (an ``after_tool`` hook): its messages,
step count and token usage, the tool trace, and the code that ran successfully. A retry
restores it (a one-shot ``before_run`` hook) and first re-runs that code in a fresh
session, so the variables the model built are there again. Charts and output from the
replay are dropped: they were already shown.

An answer moves through stages, each one an agent run over the same messages:
``work`` (the answer itself), ``verify`` (sent back once for unsourced figures) and
``revise`` (deep mode: fixing what the review found). The stage is saved too, so a
resumed answer is never sent back or reviewed twice.

What is saved is what the answer already stores (its trace holds the same code and
output), and it is deleted once the answer is saved.
"""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

import structlog
from haystack.components.agents.state import State
from haystack.components.agents.state.state_utils import replace_values
from haystack.dataclasses import ChatMessage

from app.agent.usage import TokenUsage

logger = structlog.get_logger(__name__)

Stage = Literal["work", "verify", "revise"]
_VERSION = 1


@dataclass(slots=True)
class Checkpoint:
    stage: Stage
    messages: list[dict[str, Any]]
    """The agent's messages (``ChatMessage.to_dict``), system prompt included."""
    step_count: int
    token_usage: dict[str, Any]
    """The current run's usage so far, as the Agent sums it."""
    tool_call_counts: dict[str, int]
    toolbox: dict[str, Any]
    """See AgentToolbox.snapshot."""
    plan: list[str] = field(default_factory=list)
    earlier_usage: dict[str, int] = field(default_factory=dict)
    """Usage of the planner and of the stages before this one (a TokenUsage)."""
    analysis: dict[str, Any] | None = None
    """Deep mode, once reviewed: the analysis record (plan and review)."""
    reprompted: bool = False
    """Already sent back once for unsourced figures."""
    version: int = _VERSION

    def to_json(self) -> dict[str, Any]:
        """Plain JSON. Provider metadata on messages may hold other types (timestamps,
        say): they are kept as text."""
        data: dict[str, Any] = json.loads(json.dumps(asdict(self), default=str))
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Checkpoint | None":
        """The checkpoint, or None if it was written by another version (start over)."""
        if data.get("version") != _VERSION:
            return None
        try:
            return cls(**data)
        except TypeError:
            return None

    @property
    def chat_messages(self) -> list[ChatMessage]:
        return [ChatMessage.from_dict(message) for message in self.messages]

    def progress(self) -> "Progress":
        """The answer's progress as it was when this checkpoint was saved."""
        return Progress(
            stage=self.stage,
            plan=list(self.plan),
            earlier_usage=TokenUsage(**self.earlier_usage),
            analysis=self.analysis,
            reprompted=self.reprompted,
        )


class CheckpointStore(Protocol):
    """Where an answer's checkpoint is kept (one per answer)."""

    async def load(self) -> Checkpoint | None: ...

    async def save(self, checkpoint: Checkpoint) -> None: ...


@dataclass(slots=True)
class Progress:
    """What the answer has done outside the agent's state, for the next checkpoint."""

    stage: Stage = "work"
    plan: list[str] = field(default_factory=list)
    earlier_usage: TokenUsage = field(default_factory=TokenUsage)
    """What the answer spent before the current stage's run (the plan included)."""
    analysis: dict[str, Any] | None = None
    reprompted: bool = False

    def begin(self, stage: Stage, earlier_usage: TokenUsage) -> None:
        self.stage = stage
        self.earlier_usage = earlier_usage


class SaveAfterEachStep:
    """``after_tool`` hook: checkpoint the answer once a step's tools have run."""

    def __init__(
        self,
        store: CheckpointStore,
        progress: Progress,
        toolbox_snapshot: Callable[[], dict[str, Any]],
    ) -> None:
        self._store = store
        self._progress = progress
        self._toolbox_snapshot = toolbox_snapshot

    def run(self, state: State) -> None:
        raise NotImplementedError("Checkpoints are saved from async runs only.")

    async def run_async(self, state: State) -> None:
        progress = self._progress
        checkpoint = Checkpoint(
            stage=progress.stage,
            messages=[message.to_dict() for message in state.data.get("messages") or []],
            # after_tool runs before the Agent counts the step it is in: count it here, or a
            # resumed answer would get one step more than its limit.
            step_count=int(state.data.get("step_count") or 0) + 1,
            token_usage=dict(state.data.get("token_usage") or {}),
            tool_call_counts=dict(state.data.get("tool_call_counts") or {}),
            toolbox=self._toolbox_snapshot(),
            plan=list(progress.plan),
            earlier_usage=asdict(progress.earlier_usage),
            analysis=progress.analysis,
            reprompted=progress.reprompted,
        )
        try:
            await self._store.save(checkpoint)
        except Exception:  # a missed checkpoint costs a resume, not the answer
            logger.exception("agent_checkpoint_failed")

    def to_dict(self) -> dict[str, Any]:
        return {"type": type(self).__name__}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SaveAfterEachStep":
        raise NotImplementedError("Checkpoint hooks are built per answer.")


class RestoreOnce:
    """``before_run`` hook: put a saved agent state back, on the first run only.

    The answer's later runs (verify, revise) reuse the agent and must start from their
    own messages.
    """

    def __init__(self, checkpoint: Checkpoint | None) -> None:
        self._checkpoint = checkpoint

    def run(self, state: State) -> None:
        raise NotImplementedError("Checkpoints are restored in async runs only.")

    async def run_async(self, state: State) -> None:
        checkpoint, self._checkpoint = self._checkpoint, None
        if checkpoint is None:
            return
        state.set("messages", checkpoint.chat_messages, handler_override=replace_values)
        state.set("step_count", checkpoint.step_count)
        state.set("token_usage", checkpoint.token_usage)
        counts = dict(state.data.get("tool_call_counts") or {})
        state.set("tool_call_counts", {**counts, **checkpoint.tool_call_counts})

    def to_dict(self) -> dict[str, Any]:
        return {"type": type(self).__name__}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RestoreOnce":
        raise NotImplementedError("Checkpoint hooks are built per answer.")
