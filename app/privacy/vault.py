"""Reversible masking for one answer: real values become stable placeholders and back.

``Jane Wanjiru`` becomes ``<PERSON_1>`` everywhere in the answer's model calls, so the
model can reason about "person 1" and write code that refers to it; Bella swaps the real
value back before running that code or showing the answer. Placeholders are numbered in
order of first appearance, and the conversation is masked in order, so earlier messages
get the same placeholders on every call.

The vault also records each masked value and how it was found, so the user can check
exactly what was protected. That record is saved with the answer it belongs to (the
same values are already in that answer's outputs); it never goes to logs or the audit
trail, and the API returns it partly hidden unless the user reveals it.
"""

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.privacy.detector import PiiDetector, Span, resolve_overlaps

TOKEN = re.compile(r"<([A-Z][A-Z_]*)_(\d+)>")
_MIN_KNOWN_CHARS = 3  # never exact-match tiny values such as "1" or "No"
_MAX_KNOWN_VALUES = 20_000


@dataclass(frozen=True, slots=True)
class KnownValue:
    """A value from a personal-data column, masked exactly wherever it appears."""

    entity: str
    column: str
    """Where it comes from, e.g. ``claims.insured_name``."""


@dataclass(frozen=True, slots=True)
class MaskedValue:
    token: str
    value: str
    entity: str
    method: str
    """"column", "name_recognition" or "pattern"."""
    detail: str | None
    score: float


class PrivacyVault:
    def __init__(self, detector: PiiDetector) -> None:
        self._detector = detector
        self._by_value: dict[str, MaskedValue] = {}
        self._value_of: dict[str, str] = {}
        self._numbers: Counter[str] = Counter()
        self._masked: dict[str, str] = {}
        self._known: dict[str, KnownValue] = {}
        self._known_pattern: re.Pattern[str] | None = None

    @property
    def counts(self) -> dict[str, int]:
        """Distinct values masked so far, by entity type."""
        return dict(self._numbers)

    @property
    def total(self) -> int:
        return sum(self._numbers.values())

    @property
    def masked_values(self) -> list[MaskedValue]:
        """Every value masked so far, in the order first seen."""
        return list(self._by_value.values())

    @property
    def known_entities(self) -> dict[str, str]:
        """Each value of the answer's personal-data columns -> its entity type."""
        return {value: known.entity for value, known in self._known.items()}

    def add_known(self, values: Mapping[str, KnownValue]) -> None:
        """Values to mask exactly wherever they appear (from personal-data columns)."""
        for value, known in values.items():
            value = value.strip()
            if len(value) >= _MIN_KNOWN_CHARS and len(self._known) < _MAX_KNOWN_VALUES:
                self._known.setdefault(value, known)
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
        parts: list[str] = []
        position = 0
        for span in self._spans(text):
            parts.append(text[position : span.start])
            parts.append(self._token(text[span.start : span.end], span))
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
        known = []
        for match in self._known_pattern.finditer(text) if self._known_pattern else ():
            source = self._known[match.group(0)]
            known.append(
                Span(match.start(), match.end(), source.entity, 1.5, "column", source.column)
            )
        detected = self._detector.detect(text)
        spans = resolve_overlaps([*protected, *known, *detected])
        return [s for s in spans if s.entity != "TOKEN"]

    def _token(self, value: str, span: Span) -> str:
        known = self._by_value.get(value)
        if known is not None:
            return known.token
        self._numbers[span.entity] += 1
        token = f"<{span.entity}_{self._numbers[span.entity]}>"
        score = min(span.score, 1.0)  # column matches rank above detection, but are certain
        self._by_value[value] = MaskedValue(
            token, value, span.entity, span.method, span.detail, score
        )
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
