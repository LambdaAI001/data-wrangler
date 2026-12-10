"""The conversation so far, as the agent uses it.

Two views of the same history: the recent messages as chat text (what the model reads),
and the earlier answers that ran code, paired with their questions (for the notes on how
they were computed; see app.agent.earlier_work).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from haystack.dataclasses import ChatMessage

from app.agent.earlier_work import EarlierAnswer


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    role: Literal["user", "assistant"]
    content: str
    tool_calls: Sequence[dict[str, Any]] = ()
    """For an answer: the tool calls behind it (code and output), as stored."""


def history_messages(history: Sequence[HistoryMessage], window: int) -> list[ChatMessage]:
    """At most the last ``window`` messages as chat messages (none when ``window`` is 0).

    The window moves in jumps of half its size rather than one message per question, so
    the start of the conversation the model sees stays the same for several questions in
    a row and providers can serve it from their prompt cache. It holds between half of
    ``window`` and ``window`` messages.
    """
    if window <= 0:
        return []
    messages = list(history)
    recent = messages[window_start(len(messages), window) :]
    return [
        ChatMessage.from_user(m.content)
        if m.role == "user"
        else ChatMessage.from_assistant(m.content)
        for m in recent
        if m.content
    ]


def window_start(count: int, window: int) -> int:
    """Index of the first of ``count`` messages kept by a window of ``window`` messages."""
    excess = count - window
    if excess <= 0:
        return 0
    step = -(-window // 2)  # ceil: a window of 1 still moves
    return -(-excess // step) * step


def earlier_answers(history: Sequence[HistoryMessage]) -> list[EarlierAnswer]:
    """Each earlier answer that ran code, with the question it followed, oldest first."""
    answers: list[EarlierAnswer] = []
    question = ""
    for message in history:
        if message.role == "user":
            question = message.content
        elif message.tool_calls:
            answers.append(EarlierAnswer(question, message.tool_calls))
    return answers
