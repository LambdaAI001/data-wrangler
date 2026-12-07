"""The "no number without code" checks on an answer's figures.

An answer that ran no code is accepted when every figure in it was already in front of the
model: in the question, the conversation so far, or the notes on how earlier answers were
computed. Any other figure may have been invented, so the model is asked to verify it.

For an answer that did run code, figures found in none of its code or output are counted
(``figures_outside_code``) and recorded, not enforced: some follow legitimately from the
output, and the rate decides whether this should ever become a check.
"""

import re
from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

# 1,234.56  -12  0.7955  96.77%  (not part of a word or identifier, such as "df2" or "v1.2").
_NUMBER = re.compile(r"(?<![\w.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?(?![\w.]\d)")

# Small whole numbers are everyday prose ("3 steps", "2 charts", "12 months"), not figures
# worth a second model call. Anything larger, any decimal and any percentage counts.
_TRIVIAL_MAX = 12
# Calendar years ("a forecast for 2026") are not computed figures.
_YEARS = range(1900, 2101)
# Conventional significance and confidence levels ("p < 0.05", "a 95% interval").
_CONVENTIONS = frozenset({"0.1", "0.05", "0.01", "0.001", "90", "95", "99"})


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
    if figure in _CONVENTIONS:
        return True
    return figure.isdigit() and (int(figure) <= _TRIVIAL_MAX or int(figure) in _YEARS)


def _places(figure: str) -> int:
    return len(figure.partition(".")[2])


def _rounds_from(figure: str, precise: list[Decimal]) -> bool:
    """``figure`` is a known, more precise figure rounded (1379.591667 -> 1379.59 or 1380),
    or a known fraction shown as a percentage (0.3530 -> 35.3). The same number, not new
    arithmetic."""
    places = _places(figure)
    target = Decimal(figure)
    step = Decimal(1).scaleb(-places)
    for known in precise:
        for value in (known, known * 100):
            exponent = value.as_tuple().exponent
            more_precise = isinstance(exponent, int) and -exponent > places
            if more_precise and value.quantize(step, ROUND_HALF_UP) == target:
                return True
    return False


def unverified_figures(answer: str, known: Iterable[str]) -> list[str]:
    """Figures in ``answer`` that appear in none of the ``known`` texts, sorted.

    A figure that is a rounding of a known figure counts as known.
    """
    seen: set[str] = set()
    for text in known:
        seen |= figures(text)
    new = [f for f in figures(answer) - seen if not _trivial(f)]
    if not new:
        return []
    precise = [Decimal(f) for f in seen if "." in f]
    return sorted(f for f in new if not _rounds_from(f, precise))


def figures_outside_code(
    answer: str,
    trace: Iterable[Mapping[str, Any]],
    outputs: Iterable[str],
    known: Iterable[str],
) -> list[str]:
    """Figures in an answer that ran code but that appear in none of its code, output or ``known``.

    Some are legitimate (a difference of two printed values, a rounded figure), so this is
    measured, not enforced.
    """
    code = (str((call.get("arguments") or {}).get("code", "")) for call in trace)
    return unverified_figures(answer, [*known, *outputs, *code])
