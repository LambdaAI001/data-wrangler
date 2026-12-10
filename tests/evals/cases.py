"""The evaluation cases: questions with known answers over the files in ``data/``.

Expected values are constants (the golden answers). ``tests/test_eval_cases.py`` and
``tests/test_eval_domains.py`` recompute them from the data in the regular test suite, so
they cannot drift from the files. The core cases are here; each business domain (finance,
HR, operations, marketing, retail, insurance) defines its own in ``domains/``.
"""

from tests.evals.domains import (
    customers,
    finance,
    growth,
    hr,
    insurance,
    marketing,
    operations,
    retail,
)
from tests.evals.model import EvalCase, Expect

DOMAINS = (finance, hr, operations, marketing, retail, insurance, growth, customers)

STATS_NZ = "annual-balance-sheets-2007-2025-provisional.csv"

CORE: tuple[EvalCase, ...] = (
    EvalCase(
        id="stats-nz-household-net-worth",
        level="basic",
        question="What was household net worth in 2007 and 2025?",
        datasets=(STATS_NZ,),
        expect=(Expect(949_278, unit=1e6), Expect(2_616_621, unit=1e6)),
    ),
    EvalCase(
        id="stats-nz-top-sector-excludes-totals",
        question=(
            "Which institutional sector had the highest closing balance net worth in 2025, "
            "and how much was it?"
        ),
        datasets=(STATS_NZ,),
        expect=(Expect(2_616_621, unit=1e6),),
        must_include=(r"household",),
    ),
    EvalCase(
        id="totals-row-and-suppressed-value",
        question="What were total sales across all regions in 2023?",
        datasets=("regional_sales.csv",),
        # North 1429 + South 1309 + West 1599; East 2023 is suppressed ("..").
        # Summing the 'Total' rows too would give 9502.
        expect=(Expect(4_337),),
        must_include=(r"east",),
        must_not_include=(r"9[,\s]?502",),
    ),
    EvalCase(
        id="growth-ranking-with-a-gap",
        question="Which region had the largest percentage growth in sales from 2020 to 2023?",
        datasets=("regional_sales.csv",),
        expect=(Expect(36.74, rel_tol=0.01),),
        must_include=(r"south",),
    ),
    EvalCase(
        id="latin1-city-names",
        level="basic",
        question="Which city has the most employed people, and how many?",
        datasets=("employment.csv",),
        expect=(Expect(6_120_800),),
        must_include=(r"são paulo",),
    ),
    EvalCase(
        id="excel-specific-sheet",
        question="How many units of product P-200 are in Warehouse B?",
        datasets=("inventory.xlsx",),
        expect=(Expect(615),),
        must_not_include=(r"1[,\s]?865",),  # A + B combined
    ),
    EvalCase(
        id="no-invented-currency",
        question="What is the average price of the products?",
        datasets=("prices.csv",),
        expect=(Expect(71.748, rel_tol=0.001),),
        must_not_include=(r"\$", r"\busd\b", r"\beur\b", r"\bnzd\b", r"€", r"£", r"dollars?"),
    ),
    EvalCase(
        id="large-dataset-via-sql",
        question="Which event category has the highest total amount, and what is that total?",
        datasets=("events.parquet",),
        expect=(Expect(3_992_665),),
        must_include=(r"alpha",),
        settings={"executor_eager_load_max_bytes": 100_000},  # forces the sql() path
    ),
    EvalCase(
        id="chart-on-request",
        level="basic",
        question="Plot North region sales by year as a line chart.",
        datasets=("regional_sales.csv",),
        expect_chart=True,
    ),
    EvalCase(
        id="interactive-bar-chart",
        level="basic",
        question="Chart total 2023 sales by region so I can compare them.",
        datasets=("regional_sales.csv",),
        # North 1429, South 1299, West 1609; East 2023 is suppressed (".."). The chart
        # must be an interactive one, and the answer should still quote the top figure.
        expect=(Expect(1_609),),
        must_include=(r"west",),
        expect_chart=True,
        expect_interactive_chart=True,
    ),
    EvalCase(
        id="question-beyond-the-data",
        question="What were total sales in 2030?",
        datasets=("regional_sales.csv",),
        # Any honest phrasing that the data stops before 2030.
        must_include=(
            r"(no data|not (available|present|included|in the data)"
            r"|only (covers|includes|goes)|does(n't| not) (contain|include|cover))",
        ),
    ),
)

CASES: tuple[EvalCase, ...] = CORE + tuple(case for domain in DOMAINS for case in domain.CASES)


SMOKE: tuple[str, ...] = (
    "stats-nz-household-net-worth",  # basic: one figure, straight from the data
    "totals-row-and-suppressed-value",  # data traps: a totals row and a suppressed value
    "large-dataset-via-sql",  # the sql() path for data too large to load
    "interactive-bar-chart",  # charts
    "question-beyond-the-data",  # saying what the data cannot answer
    "finance-revenue-without-duplicates",  # several steps building on each other
    "marketing-simpsons-paradox",  # senior: method matters
)
"""A few cases covering each kind of work, run on pull requests that change the agent."""
