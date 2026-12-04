"""The workspace glossary as the agent sees it.

Definitions are text people wrote, so they travel in the user's message, where the privacy
guard masks personal data, never in the system prompt (which the guard leaves as is).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class GlossaryEntry:
    term: str
    definition: str
    synonyms: list[str] = field(default_factory=list)

    def names(self) -> list[str]:
        return [self.term, *self.synonyms]


def mentions(entry: GlossaryEntry, text: str) -> bool:
    """Whether ``text`` uses the term or a synonym as a whole word (any capitalisation)."""
    return any(
        re.search(rf"(?<!\w){re.escape(name.strip())}(?!\w)", text, re.IGNORECASE)
        for name in entry.names()
        if name.strip()
    )


def _line(entry: GlossaryEntry) -> str:
    also = f" (also: {', '.join(entry.synonyms)})" if entry.synonyms else ""
    definition = " ".join(entry.definition.split())
    return f"- {entry.term}{also}: {definition}"


def glossary_context(entries: Sequence[GlossaryEntry], question: str, max_chars: int) -> str:
    """The glossary block for one question: terms the question uses first, then the rest,
    alphabetically, until ``max_chars``. Empty when there is no glossary."""
    if not entries or max_chars <= 0:
        return ""
    used = [e for e in entries if mentions(e, question)]
    rest = sorted((e for e in entries if e not in used), key=lambda e: e.term.lower())
    lines: list[str] = []
    size = 0
    for entry in [*used, *rest]:
        line = _line(entry)
        if size + len(line) + 1 > max_chars:
            continue
        lines.append(line)
        size += len(line) + 1
    if not lines:
        return ""
    left_out = len(entries) - len(lines)
    note = f"\n({left_out} more terms not shown: they did not fit.)" if left_out else ""
    return "\n".join(lines) + note


def with_glossary(question: str, context: str) -> str:
    """The question followed by the workspace's definitions, when it has any."""
    if not context:
        return question
    return (
        f"{question}\n\nWorkspace glossary (how this organisation defines these terms; when "
        f"the question uses one, apply this definition and say so):\n{context}"
    )
