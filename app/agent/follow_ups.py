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


def parse_follow_ups(text: str, question: str) -> list[str]:
    """Clean model output into at most three distinct questions."""
    seen = {question.strip().casefold()}
    out: list[str] = []
    for line in text.splitlines():
        candidate = _BULLET.sub("", line).strip().strip('"').strip()
        if not candidate or len(candidate) > _MAX_CHARS or candidate.endswith(":"):
            continue
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(candidate)
        if len(out) == MAX_FOLLOW_UPS:
            break
    return out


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
            generation_kwargs={"max_tokens": 400, "temperature": 0.4},
        )
        replies: list[ChatMessage] = result.get("replies") or []
        text = replies[0].text if replies and replies[0].text else ""
        model = replies[0].meta.get("model") if replies else None
        return FollowUps(
            questions=parse_follow_ups(text, question),
            usage=TokenUsage.of_replies(replies),
            model=model if isinstance(model, str) and model else None,
        )
