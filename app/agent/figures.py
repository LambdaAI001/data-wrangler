"""The "no number without code" safety net for answers given without running code.

An answer that ran no code is accepted when every figure in it was already in front of the
model: in the question, the conversation so far, or the notes on how earlier answers were
computed. Any other figure may have been invented, so the model is asked to verify it.
"""

import re
from collections.abc import Iterable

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


def unverified_figures(answer: str, known: Iterable[str]) -> list[str]:
    """Figures in ``answer`` that appear in none of the ``known`` texts, sorted."""
    seen: set[str] = set()
    for text in known:
        seen |= figures(text)
    return sorted(f for f in figures(answer) - seen if not _trivial(f))
