"""Scoring an answer against an EvalCase. Pure functions, unit-tested."""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from tests.evals.model import EvalCase, Expect

_MULTIPLIERS = {
    "thousand": 1e3,
    "k": 1e3,
    "million": 1e6,
    "m": 1e6,
    "mn": 1e6,
    "billion": 1e9,
    "bn": 1e9,
    "b": 1e9,
    "trillion": 1e12,
    "tn": 1e12,
}
# A number with optional digit grouping (comma, space or narrow no-break space), an
# optional decimal part, and an optional scale word right after it.
_NUMBER = re.compile(
    r"(?<![\w.])(-?\d{1,3}(?:[,\s]\d{3})+|-?\d+)(\.\d+)?\s*"
    r"(thousand|million|billion|trillion|bn|mn|tn|[kmb])?(?![a-z])",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Score:
    passed: bool
    problems: tuple[str, ...]


def numbers_in(text: str) -> list[tuple[float, float]]:
    """Every number in ``text`` as (value as written, value with its scale word applied)."""
    found = []
    for whole, decimals, scale in _NUMBER.findall(text):
        value = float(re.sub(r"[,\s]", "", whole) + (decimals or ""))
        found.append((value, value * _MULTIPLIERS.get((scale or "").lower(), 1.0)))
    return found


def mentions(text: str, expect: Expect) -> bool:
    absolute = expect.value * expect.unit
    for as_written, scaled in numbers_in(text):
        if math.isclose(as_written, expect.value, rel_tol=expect.rel_tol):
            return True
        if math.isclose(scaled, absolute, rel_tol=expect.rel_tol):
            return True
    return False


def score(
    case: EvalCase,
    answer: str,
    *,
    verified: bool,
    charts: int,
    chart_types: Sequence[str] = (),
) -> Score:
    problems = []
    if not verified:
        problems.append("no successful run_python call (unverified answer)")
    for expect in case.expect:
        if not mentions(answer, expect):
            problems.append(f"missing {expect.value:g}")
    for pattern in case.must_include:
        if not re.search(pattern, answer, re.IGNORECASE):
            problems.append(f"does not mention /{pattern}/")
    for pattern in case.must_not_include:
        if re.search(pattern, answer, re.IGNORECASE):
            problems.append(f"mentions forbidden /{pattern}/")
    if case.expect_chart and charts == 0:
        problems.append("no chart produced")
    if case.expect_interactive_chart and not any(
        t.startswith("application/vnd.vegalite") for t in chart_types
    ):
        problems.append("no interactive (Vega-Lite) chart produced")
    return Score(passed=not problems, problems=tuple(problems))
