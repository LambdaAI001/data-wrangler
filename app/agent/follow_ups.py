"""Suggested next questions after an answer (Perplexity-style "Related" questions).

One short, tool-free model call per answer. It is best effort: any failure or a slow
model just means no suggestions, never a failed turn.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import structlog
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.agent.usage import TokenUsage
from app.privacy.guard import PrivacyGuard
from app.privacy.vault import PrivacyVault

logger = structlog.get_logger(__name__)

MAX_FOLLOW_UPS = 3
_MAX_CHARS = 140
_MIN_WORDS = 3
_ANSWER_CHARS = 4000  # enough context; keeps the call cheap

_SYSTEM = """\
You suggest follow-up questions for a data analyst assistant.
Given the user's question, the assistant's answer and the datasets available, write
exactly 3 short follow-up questions the user is likely to ask next.
- Each must be answerable from the listed datasets, specific to them, and different from
  the original question and from each other.
- Under 15 words each, phrased as the user would type them.
- Output only the 3 questions, one per line, with no numbering, bullets or other text."""

_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)]|Q\d*[:.])\s*")


def parse_follow_ups(text: str, question: str, *, truncated: bool = False) -> list[str]:
    """Clean model output into at most three distinct questions. ``truncated``: the
    output hit the token limit, so its last line is unfinished."""
    seen = {question.strip().casefold()}
    out: list[str] = []
    lines = [line for line in text.splitlines() if line.strip()]
    for number, line in enumerate(lines, start=1):
        candidate = _BULLET.sub("", line).strip().strip('"').strip()
        if len(candidate) > _MAX_CHARS or candidate.endswith(":"):
            continue
        if truncated and number == len(lines):
            continue
        # A fragment ("In which") is never a suggestion, even when the cut went unreported.
        if len(candidate.split()) < _MIN_WORDS and not candidate.endswith("?"):
            continue
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
        if len(out) == MAX_FOLLOW_UPS:
            break
    return out


def _cut_off(replies: list[ChatMessage]) -> bool:
    return bool(replies) and replies[0].meta.get("finish_reason") == "length"


@dataclass(frozen=True, slots=True)
class FollowUps:
    questions: list[str] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    """Tokens the call used: counted in the answer's usage and the workspace budget."""
    model: str | None = None


class FollowUpSuggester:
    def __init__(self, generator: ChatGenerator) -> None:
        self._generator = generator

    async def suggest(
        self,
        question: str,
        answer: str,
        dataset_names: Sequence[str],
        vault: PrivacyVault | None = None,
    ) -> FollowUps:
        """Up to three follow-up questions and the call's usage; raises on model errors.

        With ``vault`` (the answer's privacy vault), the question and answer are masked
        on the way to the model and the suggestions unmasked on the way back.
        """
        datasets = ", ".join(dataset_names) or "the user's uploaded datasets"
        prompt = (
            f"Datasets: {datasets}\n\n"
            f"User question:\n{question}\n\n"
            f"Assistant answer:\n{answer[:_ANSWER_CHARS]}"
        )
        generator = PrivacyGuard(self._generator, vault) if vault else self._generator
        result = await generator.run_async(  # type: ignore[attr-defined]
            messages=[ChatMessage.from_system(_SYSTEM), ChatMessage.from_user(prompt)],
            # Thinking models count their reasoning in this limit: leave room for it.
            generation_kwargs={"max_tokens": 2048, "temperature": 0.4},
        )
        replies: list[ChatMessage] = result.get("replies") or []
        text = replies[0].text if replies and replies[0].text else ""
        model = replies[0].meta.get("model") if replies else None
        return FollowUps(
            questions=parse_follow_ups(text, question, truncated=_cut_off(replies)),
            usage=TokenUsage.of_replies(replies),
            model=model if isinstance(model, str) and model else None,
        )
