"""The shape of an evaluation case: a question with a known answer, and how to score it."""

from dataclasses import dataclass, field
from typing import Literal

Level = Literal["basic", "analyst", "senior"]
"""basic: one correct lookup or aggregate. analyst: avoids a data trap (totals rows,
suppressed values, small samples, wrong sheet). senior: needs method (statistical tests,
forecasting, regression, segmentation, anomaly detection) and judgement in the answer."""


@dataclass(frozen=True, slots=True)
class Expect:
    """A number the answer must contain.

    ``unit`` is what one of ``value`` is worth in absolute terms (1e6 for data in
    millions), so "2,616,621" and "2.62 trillion" both match 2,616,621 with unit 1e6.
    """

    value: float
    rel_tol: float = 0.005
    unit: float = 1.0


@dataclass(frozen=True, slots=True)
class EvalCase:
    id: str
    question: str
    datasets: tuple[str, ...]
    expect: tuple[Expect, ...] = ()
    must_include: tuple[str, ...] = ()
    """Regexes (case-insensitive) that must all appear in the answer."""
    must_not_include: tuple[str, ...] = ()
    expect_chart: bool = False
    expect_interactive_chart: bool = False
    """At least one chart must be an interactive Vega-Lite chart (from show_chart)."""
    settings: dict[str, object] = field(default_factory=dict)
    """Overrides for this case, e.g. a lower eager-load threshold."""
    level: Level = "analyst"
    """How senior an analyst must be to get it right (reports break results down by it)."""
    domain: str = "general"
