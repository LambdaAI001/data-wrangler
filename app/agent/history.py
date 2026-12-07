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
    """The last ``window`` messages as chat messages (none when ``window`` is 0)."""
    recent = list(history)[-window:] if window else []
    return [
        ChatMessage.from_user(m.content)
        if m.role == "user"
        else ChatMessage.from_assistant(m.content)
        for m in recent
        if m.content
    ]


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
