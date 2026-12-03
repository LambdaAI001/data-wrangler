"""A deterministic stand-in for the spaCy-backed detector (fast, exact tests)."""

import re

from haystack.dataclasses import ChatMessage

from app.privacy.detector import PiiDetector, Span

_RULES = (
    (re.compile(r"\b(?:Jane Wanjiru|Peter Otieno|Mary Akinyi)\b"), "PERSON"),
    (re.compile(r"\b[\w.]+@example\.com\b"), "EMAIL_ADDRESS"),
    (re.compile(r"\+254 ?7\d{2} ?\d{3} ?\d{3}\b"), "PHONE_NUMBER"),
)


class FakeDetector(PiiDetector):
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    def detect(self, text: str) -> list[Span]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("detector broke")
        return sorted(
            (
                Span(m.start(), m.end(), entity)
                for pattern, entity in _RULES
                for m in pattern.finditer(text)
            ),
            key=lambda span: span.start,
        )


def sent_text(calls: list[list[ChatMessage]]) -> str:
    """Everything a fake model received, as one string (text, tool calls, tool results)."""
    parts: list[str] = []
    for messages in calls:
        for message in messages:
            parts.append(message.text or "")
            parts.extend(str(call.arguments) for call in message.tool_calls)
            parts.extend(str(result.result) for result in message.tool_call_results)
    return "\n".join(parts)
