"""Reversible masking for one answer: real values become stable placeholders and back.

``Jane Wanjiru`` becomes ``<PERSON_1>`` everywhere in the answer's model calls, so the
model can reason about "person 1" and write code that refers to it; Bella swaps the real
value back before running that code or showing the answer. The map lives in memory for
one answer only and is never stored. Placeholders are numbered in order of first
appearance, and the conversation is masked in order, so earlier messages get the same
placeholders on every call.
"""

import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from app.privacy.detector import PiiDetector, Span, resolve_overlaps

TOKEN = re.compile(r"<([A-Z][A-Z_]*)_(\d+)>")
_MIN_KNOWN_CHARS = 3  # never exact-match tiny values such as "1" or "No"
_MAX_KNOWN_VALUES = 20_000


class PrivacyVault:
    def __init__(self, detector: PiiDetector) -> None:
        self._detector = detector
        self._token_of: dict[str, str] = {}
        self._value_of: dict[str, str] = {}
        self._numbers: Counter[str] = Counter()
        self._masked: dict[str, str] = {}
        self._known: dict[str, str] = {}
        self._known_pattern: re.Pattern[str] | None = None

    @property
    def counts(self) -> dict[str, int]:
        """Distinct values masked so far, by entity type."""
        return dict(self._numbers)

    @property
    def total(self) -> int:
        return sum(self._numbers.values())

    def add_known(self, values: Mapping[str, str]) -> None:
        """Values to mask exactly wherever they appear (from personal-data columns)."""
        for value, entity in values.items():
            value = value.strip()
            if len(value) >= _MIN_KNOWN_CHARS and len(self._known) < _MAX_KNOWN_VALUES:
                self._known.setdefault(value, entity)
        if self._known:
            longest_first = sorted(self._known, key=len, reverse=True)
            alternatives = "|".join(re.escape(value) for value in longest_first)
            self._known_pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)")
        self._masked.clear()

    def mask(self, text: str) -> str:
        """``text`` with personal data replaced by placeholders (cached per text)."""
        if not text:
            return text
        cached = self._masked.get(text)
        if cached is not None:
            return cached
        spans = self._spans(text)
        parts: list[str] = []
        position = 0
        for span in spans:
            parts.append(text[position : span.start])
            parts.append(self._token(text[span.start : span.end], span.entity))
            position = span.end
        parts.append(text[position:])
        masked = "".join(parts)
        self._masked[text] = masked
        self._masked[masked] = masked  # masking is idempotent
        return masked

    def unmask(self, text: str) -> str:
        """Placeholders back to real values; unknown placeholders are left alone."""
        if "<" not in text:
            return text
        return TOKEN.sub(lambda m: self._value_of.get(m.group(0), m.group(0)), text)

    def mask_value(self, value: Any) -> Any:
        """Mask every string inside a JSON-like value (tool-call arguments)."""
        return _map_strings(value, self.mask)

    def unmask_value(self, value: Any) -> Any:
        return _map_strings(value, self.unmask)

    def _spans(self, text: str) -> list[Span]:
        protected = [Span(m.start(), m.end(), "TOKEN", 2.0) for m in TOKEN.finditer(text)]
        known = [
            Span(m.start(), m.end(), self._known[m.group(0)], 1.5)
            for m in (self._known_pattern.finditer(text) if self._known_pattern else ())
        ]
        detected = self._detector.detect(text)
        spans = resolve_overlaps([*protected, *known, *detected])
        return [s for s in spans if s.entity != "TOKEN"]

    def _token(self, value: str, entity: str) -> str:
        token = self._token_of.get(value)
        if token is None:
            self._numbers[entity] += 1
            token = f"<{entity}_{self._numbers[entity]}>"
            self._token_of[value] = token
            self._value_of[token] = value
        return token


def _map_strings(value: Any, transform: Any) -> Any:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, dict):
        return {key: _map_strings(item, transform) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_map_strings(item, transform) for item in value]
    return value
