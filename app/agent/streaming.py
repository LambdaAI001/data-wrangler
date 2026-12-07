"""Streaming the agent's answer text while the model writes it.

The model's text arrives as many small chunks. ``AnswerStream`` is the Haystack streaming
callback: it forwards only the assistant's text (never tool-call arguments, tool results
or reasoning), coalesced into ``AnswerDeltaEvent``s so the turn's event stream is not
flooded, and it emits ``AnswerResetEvent`` whenever the text streamed so far turns out
not to be the final answer:

- the model goes on to call tools (the text was narration before the tool step);
- the answer is sent back for verification with code (the caller calls ``reset``);
- a fallback model takes over after the primary failed mid-answer.

The start of each draft is held back until it reaches ``hold_chars``. Narration before a
tool call ("Let me check the data.") is usually shorter, so it is dropped without ever
being shown in the answer: it goes out as a ``NoteEvent`` instead (clients show it in the
analysis steps), rather than appearing and being erased. Narration that was already
showing is reset as before (clients keep the reset draft as a note). A real answer passes
the threshold within moments, and the end-of-run ``flush`` sends whatever is held.

Every agent event, tool events included, goes out through this stream, so a reset always
precedes the tool events that follow it. The final ``answer`` event stays authoritative.
Answer text is never logged or put on spans.
"""

import math
import time
from collections.abc import Callable

import structlog
from haystack.dataclasses import StreamingChunk

from app.agent.events import (
    AgentEvent,
    AnswerDeltaEvent,
    AnswerResetEvent,
    EmitEvent,
    NoteEvent,
)

logger = structlog.get_logger(__name__)

FLUSH_INTERVAL_S = 0.075
FLUSH_CHARS = 200
HOLD_CHARS = 160
NOTE_MAX_CHARS = 1_000


class AnswerStream:
    def __init__(
        self,
        emit: EmitEvent,
        *,
        flush_interval_s: float = FLUSH_INTERVAL_S,
        flush_chars: int = FLUSH_CHARS,
        hold_chars: int = HOLD_CHARS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._emit = emit
        self._flush_interval_s = flush_interval_s
        self._flush_chars = flush_chars
        self._hold_chars = hold_chars
        self._draft_chars = 0
        """Text received for the current draft, sent or not."""
        self._clock = clock
        self._pending: list[str] = []
        self._pending_chars = 0
        self._last_flush = -math.inf  # the first text goes out at once
        self._sent = False
        """Deltas went out since the last reset (so a reset is owed if the draft dies)."""
        self._draft_model: str | None = None
        self._in_tool_calls = False
        self._broken = False

    async def emit(self, event: AgentEvent) -> None:
        """Send a tool or artifact event, after closing any open draft.

        Text in the same model reply as tool calls is narration, not the answer: a draft
        already showing is flushed and reset before the tool events; one still held back
        is dropped. Failures propagate, as before.
        """
        await self._close_draft(keep_pending=True)
        self._in_tool_calls = False
        await self._emit(event)

    async def on_chunk(self, chunk: StreamingChunk) -> None:
        """Haystack streaming callback (passed to ``Agent.run_async``)."""
        if chunk.tool_call_result is not None:
            # The agent streams each tool result after running it: the tool step is over.
            self._in_tool_calls = False
            return
        if not chunk.tool_calls and (not chunk.content or self._in_tool_calls):
            # Empty, reasoning-only, usage-only, or text after a tool call in the same reply.
            return
        model = chunk.meta.get("model")
        model = model if isinstance(model, str) and model else None
        if model is not None and self._draft_model is not None and model != self._draft_model:
            # A different model is answering: the primary failed and the fallback took
            # over. What the primary wrote is not the answer, not even narration.
            logger.info("answer_stream_model_switched")
            await self._close_draft(keep_pending=False)
        if chunk.tool_calls:
            # Never stream tool-call arguments. Text before them was narration.
            self._in_tool_calls = True
            await self._close_draft(keep_pending=True, narration=True)
            return
        if model is not None:
            self._draft_model = model
        self._pending.append(chunk.content)
        self._pending_chars += len(chunk.content)
        self._draft_chars += len(chunk.content)
        if self._draft_chars < self._hold_chars:
            return  # possibly narration before a tool call: not shown yet
        if (
            self._pending_chars >= self._flush_chars
            or self._clock() - self._last_flush >= self._flush_interval_s
        ):
            await self.flush()

    async def flush(self) -> None:
        """Send any buffered text now (call when the model has finished a run)."""
        if not self._pending:
            return
        text = "".join(self._pending)
        self._pending.clear()
        self._pending_chars = 0
        self._last_flush = self._clock()
        if await self._send(AnswerDeltaEvent(text)):
            self._sent = True

    async def reset(self) -> None:
        """Discard the draft: it will not be the final answer."""
        await self._close_draft(keep_pending=False)

    async def _close_draft(self, *, keep_pending: bool, narration: bool = False) -> None:
        held = "" if self._sent else "".join(self._pending).strip()
        # Text still held back when the draft closes was never shown: no reset needed.
        if keep_pending and self._sent:
            await self.flush()
        else:
            self._pending.clear()
            self._pending_chars = 0
        if narration and held:
            await self._send(NoteEvent(held[:NOTE_MAX_CHARS]))
        self._draft_chars = 0
        self._draft_model = None
        if self._sent:
            self._sent = False
            await self._send(AnswerResetEvent())

    async def _send(self, event: AnswerDeltaEvent | AnswerResetEvent | NoteEvent) -> bool:
        """Send a draft event; returns False if it was not sent.

        An error here must not escape into the chat generator: the fallback generator
        would treat it as a model failure and answer again. Streaming the draft is a
        nicety, so after one failure it stops for this turn; the answer is unaffected.
        """
        if self._broken:
            return False
        try:
            await self._emit(event)
        except Exception as exc:  # noqa: BLE001  (must not reach the generator; see above)
            self._broken = True
            logger.warning("answer_stream_emit_failed", error_type=type(exc).__name__)
            return False
        return True
