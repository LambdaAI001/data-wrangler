"""Writing up what an analysis established when it runs out of steps.

When the agent reaches its step limit, the work done so far is not thrown away: one
tool-free model call writes up what the successful code runs showed, says plainly that
the analysis was not finished, and suggests a narrower next question. With nothing
established (no successful run) or if the call fails, the caller falls back to the
generic step-limit answer.

The question and the code notes go in the user message, so the privacy guard masks them.
"""

from collections.abc import Sequence
from typing import Any

import structlog
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.agent.earlier_work import code_notes
from app.agent.streaming import AnswerStream
from app.agent.usage import TokenUsage

logger = structlog.get_logger(__name__)

# The last runs are the ones closest to an answer.
_RUNS = 6
_OUTPUT_CHARS = 1_500

_SYSTEM = """\
You are Bella, a data analyst. Your analysis reached its step limit before you finished,
and you can no longer run code. Write the most useful answer you can for a business
reader from the code and output you are given:
- Start by saying plainly that the analysis was not finished.
- Report only figures that appear in the output; never estimate, calculate or invent one.
  Long decimals may be rounded to two places, with thousands separators (1,379.59, not
  1379.591667). Write figures as plain text, never in code formatting.
- Say what was established and what is still open, then suggest a narrower question
  that could be answered next.
Use Markdown, keep it short, and do not show code."""


async def write_up_partial(
    generator: ChatGenerator,
    question: str,
    trace: Sequence[dict[str, Any]],
    stream: AnswerStream,
    generation_kwargs: dict[str, Any],
) -> tuple[str, TokenUsage] | None:
    """A streamed write-up of the partial analysis, or None when there is nothing to say."""
    notes = code_notes(trace, runs=_RUNS, output_chars=_OUTPUT_CHARS)
    if not notes:
        return None
    prompt = f"Question:\n{question}\n\nThe code you ran and its output, oldest first:\n{notes}"
    await stream.reset()
    try:
        result = await generator.run_async(  # type: ignore[attr-defined]
            messages=[ChatMessage.from_system(_SYSTEM), ChatMessage.from_user(prompt)],
            streaming_callback=stream.on_chunk,
            generation_kwargs=generation_kwargs,
        )
    except Exception as exc:  # noqa: BLE001  (the generic step-limit answer still stands)
        logger.warning("partial_write_up_failed", error_type=type(exc).__name__)
        await stream.reset()
        return None
    await stream.flush()
    replies: list[ChatMessage] = result.get("replies") or []
    text = (replies[0].text or "").strip() if replies else ""
    if not text:
        await stream.reset()
        return None
    return text, TokenUsage.of_replies(replies)
