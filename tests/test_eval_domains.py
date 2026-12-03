"""The domain eval cases' golden answers, recomputed from the committed data files.

Each test also checks that the planted fact still holds (the trap is really there), so a
regenerated file can never quietly turn a hard case into an easy one.
"""

import math
from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.cases import CASES
from tests.evals.domains import operations
from tests.evals.model import EvalCase

DATA = Path(__file__).parent / "evals" / "data"


def _case(case_id: str) -> EvalCase:
    return next(c for c in CASES if c.id == case_id)


def _values(case_id: str) -> list[float]:
    return [e.value for e in _case(case_id).expect]


def test_every_domain_case_uses_files_that_exist() -> None:
    for case in CASES:
        for name in case.datasets:
            assert (DATA / name).exists(), (case.id, name)


def test_finance_revenue_duplicates_margin_and_spike() -> None:
    ledger = pd.read_csv(DATA / "finance_ledger.csv")
    assert ledger.entry_id.duplicated().sum() == 36  # the trap
    clean = ledger.drop_duplicates("entry_id")
    revenue = clean[clean.account == "Revenue"].amount.sum()
    assert math.isclose(revenue, _values("finance-revenue-without-duplicates")[0], abs_tol=0.01)
    totals = clean.pivot_table(
        index="product_line", columns="account", values="amount", aggfunc="sum"
    )
    margin = (totals.Revenue - totals.COGS) / totals.Revenue * 100
    assert margin.idxmax() == "Health"
    assert round(margin.max(), 2) == _values("finance-gross-margin-by-line")[0]
    it = (
        clean[(clean.account == "Opex:IT") & (clean.cost_centre == "Kisumu")]
        .set_index("date")
        .amount
    )
    assert it.idxmax() == "2024-11-28"
    assert round(it.max(), 2) == _values("finance-opex-anomaly")[0]
    assert it.max() > 3 * it.drop("2024-11-28").median()


def test_hr_attrition_overtime_and_tenure() -> None:
    staff = pd.read_csv(DATA / "hr_employees.csv")
    staff["left"] = staff.left_company.eq("Yes")
    by_department = staff.groupby("department")["left"].agg(["mean", "count"])
    assert by_department.at["Legal", "mean"] == 0.4  # highest, but tiny:
    assert by_department.at["Legal", "count"] == 5
    sizable = by_department[by_department["count"] >= 100]
    assert sizable["mean"].idxmax() == "Sales"
    assert round(sizable["mean"].max() * 100, 2) == _values("hr-attrition-small-department")[0]
    overtime = staff.groupby("overtime")["left"].mean() * 100
    assert [round(overtime["Yes"], 2), round(overtime["No"], 2)] == _values(
        "hr-overtime-significance"
    )
    counts = pd.crosstab(staff["overtime"], staff["left"]).to_numpy().astype(float)
    expected = counts.sum(1, keepdims=True) * counts.sum(0, keepdims=True) / counts.sum()
    chi2 = ((counts - expected) ** 2 / expected).sum()
    assert math.erfc(math.sqrt(chi2 / 2)) < 0.001  # significant (chi-square, 1 df)
    tenure = staff.groupby("left")["tenure_years"].mean()
    assert [round(tenure[True], 2), round(tenure[False], 2)] == _values("hr-tenure-of-leavers")


def test_operations_weekdays_outage_and_forecast() -> None:
    demand = pd.read_csv(DATA / "ops_daily_demand.csv", parse_dates=["date"])
    recorded = demand[demand.units > 0]
    assert recorded.groupby(recorded.date.dt.day_name()).units.mean().idxmax() == "Saturday"
    zeros = demand[demand.units == 0].date.dt.strftime("%Y-%m-%d").tolist()
    assert zeros == [f"2024-08-{day}" for day in range(12, 19)]
    forecast = operations.january_2025_expected_total()
    assert round(forecast, 1) == _values("ops-forecast-january")[0]


def test_marketing_simpsons_paradox_and_ab_test() -> None:
    funnel = pd.read_csv(DATA / "marketing_funnel.csv")
    funnel["rate"] = funnel.conversions / funnel.sessions * 100
    overall = funnel.groupby("channel")[["conversions", "sessions"]].sum()
    assert (overall.conversions / overall.sessions).idxmax() == "Social"  # overall winner
    by_device = funnel.pivot(index="device", columns="channel", values="rate")
    assert (by_device.Search > by_device.Social).all()  # ...loses on every device
    assert by_device.Search.tolist() == _values("marketing-simpsons-paradox")
    ab = pd.read_csv(DATA / "ab_test.csv")
    rates = ab.groupby("variant").converted.agg(["mean", "count", "sum"])
    assert (rates["mean"] * 100).round(2).tolist() == _values("marketing-ab-test-significance")
    pooled = rates["sum"].sum() / rates["count"].sum()
    se = math.sqrt(pooled * (1 - pooled) * (1 / rates["count"]["A"] + 1 / rates["count"]["B"]))
    z = (rates["mean"]["B"] - rates["mean"]["A"]) / se
    assert math.erfc(abs(z) / math.sqrt(2)) < 0.05  # significant (two-proportion z-test)


def test_retail_elasticity() -> None:
    prices = pd.read_csv(DATA / "retail_price_units.csv")
    slopes = {
        product: np.polyfit(np.log(group.price), np.log(group.units), 1)[0]
        for product, group in prices.groupby("product")
    }
    assert min(slopes, key=lambda p: slopes[p]) == "Product X"  # most elastic
    assert -1.32 <= slopes["Product X"] <= -1.25  # the band the case accepts


def test_insurance_loss_ratio_and_typical_claim() -> None:
    claims = pd.read_csv(DATA / "insurance_claims.csv")
    premiums = pd.read_csv(DATA / "insurance_premiums.csv").set_index("region").earned_premium
    loss_ratio = (claims.groupby("region").amount.sum() / premiums * 100).round(2)
    assert [loss_ratio["Coast"], loss_ratio["Western"]] == _values("insurance-loss-ratio")
    stats = claims.groupby("region").amount.agg(["mean", "median"])
    assert stats["mean"].idxmax() == "Coast"  # the trap: three huge claims
    assert stats["median"].idxmax() == "Western"  # the typical claim
