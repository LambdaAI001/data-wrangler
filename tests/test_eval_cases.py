"""The eval suite's own checks: golden answers match the data, and scoring is right."""

from pathlib import Path

import pandas as pd
import pytest

from tests.evals.cases import CASES, STATS_NZ
from tests.evals.model import EvalCase, Expect
from tests.evals.run import write_reports
from tests.evals.scoring import mentions, numbers_in, score

DATA = Path(__file__).parent / "evals" / "data"


def _case(case_id: str) -> EvalCase:
    return next(c for c in CASES if c.id == case_id)


def test_every_case_uses_files_that_exist() -> None:
    for case in CASES:
        for name in case.datasets:
            assert (DATA / name).exists(), (case.id, name)
    assert len({c.id for c in CASES}) == len(CASES)


def test_golden_answers_match_the_data() -> None:
    sales = pd.read_csv(DATA / "regional_sales.csv", keep_default_na=False)
    sales["v"] = pd.to_numeric(sales["sales"], errors="coerce")
    real = sales[sales.region != "Total"]
    assert (
        real[real.year == 2023].v.sum() == _case("totals-row-and-suppressed-value").expect[0].value
    )
    by_region_2023 = real[real.year == 2023].set_index("region").v
    assert by_region_2023.idxmax() == "West"
    assert by_region_2023.max() == _case("interactive-bar-chart").expect[0].value
    wide = real.pivot(index="region", columns="year", values="v")
    growth = (wide[2023] / wide[2020] - 1) * 100
    assert growth.idxmax() == "South"
    assert growth.max() == pytest.approx(
        _case("growth-ranking-with-a-gap").expect[0].value, abs=0.01
    )

    employment = pd.read_csv(DATA / "employment.csv", encoding="latin-1")
    top = employment.sort_values("employed", ascending=False).iloc[0]
    assert (top["city"], top["employed"]) == (
        "São Paulo",
        _case("latin1-city-names").expect[0].value,
    )

    sheet_b = pd.read_excel(DATA / "inventory.xlsx", sheet_name="Warehouse B")
    p200 = sheet_b.loc[sheet_b["product"] == "P-200", "units"].iloc[0]
    assert p200 == _case("excel-specific-sheet").expect[0].value

    prices = pd.read_csv(DATA / "prices.csv")
    assert prices.price.mean() == pytest.approx(_case("no-invented-currency").expect[0].value)

    events = pd.read_parquet(DATA / "events.parquet")
    totals = events.groupby("category").amount.sum()
    assert (totals.idxmax(), totals.max()) == (
        "alpha",
        _case("large-dataset-via-sql").expect[0].value,
    )

    nz = pd.read_csv(DATA / STATS_NZ, keep_default_na=False)
    nz["v"] = pd.to_numeric(nz.Values, errors="coerce")
    households = nz[
        (nz.Inst_sector == "Households") & (nz.Descriptor == "Closing balance net worth")
    ]
    by_year = dict(zip(households.Period.round().astype(int), households.v, strict=True))
    assert [by_year[2007], by_year[2025]] == [
        e.value for e in _case("stats-nz-household-net-worth").expect
    ]


def test_the_large_dataset_case_really_takes_the_sql_path() -> None:
    case = _case("large-dataset-via-sql")
    threshold = case.settings["executor_eager_load_max_bytes"]
    assert isinstance(threshold, int)
    assert (DATA / "events.parquet").stat().st_size > threshold


@pytest.mark.parametrize(
    ("text", "expect", "found"),
    [
        ("Net worth was NZ$949,278m in 2007.", Expect(949_278, unit=1e6), True),
        ("about 2.62 trillion dollars", Expect(2_616_621, unit=1e6, rel_tol=0.005), True),
        ("2 616 621", Expect(2_616_621), True),
        ("total of 4,337 units", Expect(4_337), True),
        ("growth of 36.7%", Expect(36.74, rel_tol=0.01), True),
        ("total of 4,377 units", Expect(4_337), False),
        ("version 2.0.1", Expect(2_616_621), False),
    ],
)
def test_numbers_are_found_in_any_reasonable_format(text: str, expect: Expect, found: bool) -> None:
    assert mentions(text, expect) is found


def test_numbers_in_reads_scales() -> None:
    assert numbers_in("3.5 billion and 12k") == [(3.5, 3.5e9), (12.0, 12_000.0)]


def test_reports_are_written_as_utf8(tmp_path: Path) -> None:
    # Regression: report.json used the platform encoding and crashed on Windows when an
    # answer contained U+2212 (the minus sign).
    report = {"results": [{"answer": "A fall of \u22123.5% in São Paulo"}]}

    write_reports(tmp_path, report, "summary ✓")

    assert "\u22123.5%" in (tmp_path / "report.json").read_text(encoding="utf-8")
    assert (tmp_path / "report.md").read_text(encoding="utf-8") == "summary ✓"


def test_score_reports_every_problem() -> None:
    case = _case("no-invented-currency")

    good = score(case, "The average price is 71.75.", verified=True, charts=0)
    bad = score(case, "The average is $70.", verified=False, charts=0)

    assert good.passed
    assert not bad.passed
    assert len(bad.problems) == 3  # unverified, wrong number, invented currency


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("elasticity of -1.278 (95% CI: -1.355 to -1.202)", True),
        ("an elasticity of -1.3, so demand is elastic", True),
        ("elasticity is -1.25", True),
        ("elasticity is -1.33", False),
        ("elasticity is -11.27", False),
        ("elasticity is -1.2", False),
    ],
)
def test_the_elasticity_is_found_at_any_precision(text: str, found: bool) -> None:
    assert score(_case("retail-price-elasticity"), text, verified=True, charts=0).passed is found


@pytest.mark.parametrize("case_id", ["hr-overtime-significance", "marketing-ab-test-significance"])
def test_significance_cases_judge_the_headline_not_every_caveat(case_id: str) -> None:
    case = _case(case_id)
    caveat = (
        "Yes: the difference is statistically significant (p < 0.001).\n\n"
        "In Sales alone the difference is not statistically significant (p = 0.22)."
    )
    denial = "No: the difference is not statistically significant (p = 0.31).\n\nDetails."

    assert not any("forbidden" in p for p in score(case, caveat, verified=True, charts=0).problems)
    assert any("forbidden" in p for p in score(case, denial, verified=True, charts=0).problems)


def test_interactive_chart_case_needs_a_vegalite_chart() -> None:
    case = _case("interactive-bar-chart")
    answer = "West had the highest 2023 sales: 1,609."

    png_only = score(case, answer, verified=True, charts=1, chart_types=["image/png"])
    interactive = score(
        case, answer, verified=True, charts=1, chart_types=["application/vnd.vegalite.v6+json"]
    )

    assert png_only.problems == ("no interactive (Vega-Lite) chart produced",)
    assert interactive.passed
