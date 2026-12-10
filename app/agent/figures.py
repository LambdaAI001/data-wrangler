"""The "no number without code" checks on an answer's figures.

Every figure in an answer must trace back to something the model had in front of it: the
output (or code) of a run in this answer, the question, the conversation so far, or the
notes on how earlier answers were computed. :func:`check_figures` finds, for each figure,
where it came from, and lists those that came from nowhere.

A figure counts as found when it appears as printed, or as an analyst would write it:
- rounded from a more precise value (1379.591667 -> 1379.59 or 1,380);
- a printed fraction shown as a percentage (0.3530 -> 35.3%);
- scaled with a unit word or suffix (1,234,567 -> 1.2M, 1.23 million, KES 1.2bn).

Everyday prose numbers (up to 12), powers of ten (per 1,000 people), calendar years and
conventional levels (p < 0.05, a 95% interval) are never checked. The agent asks the model
to verify an answer once when any figure came from nowhere; see app.agent.service.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

# 1,234.56  -12  0.7955  96.77%  (not part of a word or identifier, such as "df2" or "v1.2").
_NUMBER = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?(?![\w.]\d)")
# A number with a scale: 1.2M, 3.4 million, 12k, 1.5bn, 2 billion.
_SCALED = re.compile(
    r"(?<![\w.])[-+]?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s?"
    r"(k|K|thousand|M|mn|million|B|bn|billion)(?![a-zA-Z])"
)
_SCALES = {
    "k": 10**3,
    "K": 10**3,
    "thousand": 10**3,
    "M": 10**6,
    "mn": 10**6,
    "million": 10**6,
    "B": 10**9,
    "bn": 10**9,
    "billion": 10**9,
}

# Small whole numbers are everyday prose ("3 steps", "2 charts", "12 months"), not figures
# worth a second model call. Anything larger, any decimal and any percentage counts.
_TRIVIAL_MAX = 12
# Calendar years ("a forecast for 2026") are not computed figures.
_YEARS = range(1900, 2101)
# Conventional significance and confidence levels ("p < 0.05", "a 95% interval").
_CONVENTIONS = frozenset({"0.1", "0.05", "0.01", "0.001", "90", "95", "99"})
# Powers of ten are units and scales ("per 1,000 people", "each 100 of spend"); a computed
# figure that comes out exactly at one is rare enough not to check.
_POWER_OF_TEN = re.compile(r"10+")

CONTEXT = "context"
"""Source of a figure that was in the question, the conversation or the earlier notes."""


@dataclass(frozen=True, slots=True)
class FigureCheck:
    sources: dict[str, str] = field(default_factory=dict)
    """Each checked figure (normalised) and where it came from: a code run's call id, or
    :data:`CONTEXT`."""
    unsupported: list[str] = field(default_factory=list)
    """Figures found nowhere, sorted."""

    def to_record(self) -> dict[str, Any] | None:
        """As stored with the answer; None when the answer states no checked figure."""
        if not self.sources and not self.unsupported:
            return None
        return {"sources": dict(self.sources), "unsupported": list(self.unsupported)}


def _normalise(token: str) -> str:
    """'1,869.290' -> '1869.29', '950.00' -> '950', '+5%' -> '5'."""
    text = token.lstrip("+-").rstrip("%").replace(",", "")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def figures(text: str) -> set[str]:
    """The numbers in ``text``, normalised so formatting differences don't matter."""
    return {_normalise(match.group()) for match in _NUMBER.finditer(text)}


def _trivial(figure: str) -> bool:
    if figure in _CONVENTIONS or _POWER_OF_TEN.fullmatch(figure):
        return True
    return figure.isdigit() and (int(figure) <= _TRIVIAL_MAX or int(figure) in _YEARS)


def _places(figure: str) -> int:
    return len(figure.partition(".")[2])


def _decimal(figure: str) -> Decimal | None:
    try:
        return Decimal(figure)
    except InvalidOperation:
        return None


def _scales_in(answer: str) -> dict[str, set[int]]:
    """For each figure written with a scale in ``answer``, the scales it was written with."""
    scaled: dict[str, set[int]] = {}
    for match in _SCALED.finditer(answer):
        scaled.setdefault(_normalise(match.group(1)), set()).add(_SCALES[match.group(2)])
    return scaled


class _Source:
    """What one source (a code run, or the context) makes known."""

    def __init__(self, texts: Iterable[str]) -> None:
        self.exact: set[str] = set()
        for text in texts:
            self.exact |= figures(text)
        self.values = [v for f in self.exact if (v := _decimal(f)) is not None]

    def supports(self, figure: str, scales: set[int]) -> bool:
        if figure in self.exact:
            return True
        target = _decimal(figure)
        if target is None:
            return False
        places = _places(figure)
        step = Decimal(1).scaleb(-places)
        for known in self.values:
            # Rounded, or a fraction as a percentage: only from a more precise value.
            for value in (known, known * 100):
                if _more_precise(value, places) and _rounds_to(value, step, target):
                    return True
            # Scaled: 1234567 -> 1.2M (any precision, the scale already rounds).
            for scale in scales:
                if _rounds_to(known / scale, step, target):
                    return True
        return False


def _more_precise(value: Decimal, places: int) -> bool:
    exponent = value.as_tuple().exponent
    return isinstance(exponent, int) and -exponent > places


def _rounds_to(value: Decimal, step: Decimal, target: Decimal) -> bool:
    try:
        return value.quantize(step, ROUND_HALF_UP) == target
    except InvalidOperation:  # far too large for the step
        return False


def check_figures(
    answer: str,
    runs: Mapping[str, str],
    context: Iterable[str],
) -> FigureCheck:
    """Where each figure in ``answer`` came from.

    ``runs`` maps each code run's call id to what it makes known (its code and output);
    ``context`` holds the question, the conversation and the notes on earlier work. A
    figure is credited to the context first, then to the earliest run that supports it.
    """
    wanted = sorted(f for f in figures(answer) if not _trivial(f))
    if not wanted:
        return FigureCheck()
    scales = _scales_in(answer)
    sources = [(CONTEXT, _Source(context))]
    sources += [(call_id, _Source([text])) for call_id, text in runs.items()]
    found: dict[str, str] = {}
    unsupported: list[str] = []
    for figure in wanted:
        source = next(
            (name for name, known in sources if known.supports(figure, scales.get(figure, set()))),
            None,
        )
        if source is None:
            unsupported.append(figure)
        else:
            found[figure] = source
    return FigureCheck(found, unsupported)


def tool_texts(trace: Iterable[Mapping[str, Any]], outputs: Mapping[str, str]) -> dict[str, str]:
    """What each successful tool call makes known, by call id: its arguments (the code of a
    run) and its output as the model saw it (``outputs``), else as kept in the trace.

    Dataset descriptions count too: their figures (row and null counts, summaries) were
    computed by Bella from the data, not by the model.
    """
    texts: dict[str, str] = {}
    for call in trace:
        if call.get("is_error"):
            continue
        call_id = str(call.get("call_id", ""))
        arguments = " ".join(str(v) for v in (call.get("arguments") or {}).values())
        output = outputs.get(call_id, str(call.get("output", "")))
        texts[call_id] = f"{arguments}\n{output}"
    return texts


def unverified_figures(answer: str, known: Iterable[str]) -> list[str]:
    """Figures in ``answer`` that appear in none of the ``known`` texts, sorted."""
    return check_figures(answer, {}, known).unsupported
