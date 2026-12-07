"""Notes on how earlier answers in a conversation were computed.

The history the model sees is the conversation's text: questions and written answers. The
code and its output are not part of it, and nothing computed earlier survives between turns
(each run starts from the datasets). Without notes, a follow-up such as "now predict for a
60-year-old" has to rediscover the data and rebuild the model from scratch.

The notes go into the user message (like the glossary), never the system prompt, so the
privacy guard masks them like the rest of the conversation.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Per code run: enough for a typical analysis script and its key printout.
_CODE_CHARS = 1_500
_OUTPUT_CHARS = 600
# Per answer: the final runs are the ones that produced the figures in it.
_RUNS_PER_ANSWER = 2


@dataclass(frozen=True, slots=True)
class EarlierAnswer:
    """One earlier answer: the question it answered and the code runs behind it."""

    question: str
    tool_calls: Sequence[Mapping[str, Any]]


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else f"{text[:limit].rstrip()}\n[… cut]"


def _successful_runs(tool_calls: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        call
        for call in tool_calls
        if call.get("tool") == "run_python"
        and not call.get("is_error")
        and isinstance((call.get("arguments") or {}).get("code"), str)
    ]


def code_notes(
    tool_calls: Sequence[Mapping[str, Any]],
    *,
    runs: int = _RUNS_PER_ANSWER,
    output_chars: int = _OUTPUT_CHARS,
) -> str:
    """The last ``runs`` successful code runs, each as its code and output, oldest first."""
    parts = []
    for run in _successful_runs(tool_calls)[-runs:] if runs > 0 else []:
        code = _clip(str(run["arguments"]["code"]), _CODE_CHARS)
        output = _clip(str(run.get("output") or "(printed nothing)"), output_chars)
        parts.append(f"Code:\n```python\n{code}\n```\nOutput:\n```\n{output}\n```")
    return "\n".join(parts)


def _note(number: int, answer: EarlierAnswer) -> str | None:
    notes = code_notes(answer.tool_calls)
    if not notes:
        return None
    return f"Earlier answer {number}, to: {_clip(answer.question, 200)}\n{notes}"


def earlier_work_context(answers: Sequence[EarlierAnswer], max_answers: int, max_chars: int) -> str:
    """Notes on the most recent answers that ran code, newest last, within ``max_chars``.

    Older answers are dropped first when the notes would not fit.
    """
    if max_answers <= 0 or max_chars <= 0:
        return ""
    notes: list[str] = []
    used = 0
    numbered = list(enumerate(answers, start=1))
    for number, answer in reversed(numbered):
        if len(notes) == max_answers:
            break
        note = _note(number, answer)
        if note is None:
            continue
        if used + len(note) > max_chars:
            break
        notes.append(note)
        used += len(note)
    return "\n\n".join(reversed(notes))


def with_earlier_work(question: str, context: str) -> str:
    """The question followed by the notes on earlier work, when there are any."""
    if not context:
        return question
    return (
        f"{question}\n\nHow earlier answers in this conversation were computed (your own "
        "code and its output; nothing from those runs is still loaded). Reuse or adapt this "
        "code instead of starting over when the question builds on an earlier answer:\n"
        f"{context}"
    )
