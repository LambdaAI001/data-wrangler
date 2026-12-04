"""Golden answers for the senior growth and customer cases, recomputed with the statistics
libraries Bella's sandbox provides. Each test also checks that the naive method really
gives a wrong answer, so the case keeps testing method, not luck."""

import math
from pathlib import Path

import pandas as pd
import statsmodels.formula.api as smf
from lifelines import KaplanMeierFitter
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler
from statsmodels.stats.proportion import proportions_ztest

from tests.evals.cases import CASES
from tests.evals.model import EvalCase, Expect

DATA = Path(__file__).parent / "evals" / "data"


def _case(case_id: str) -> EvalCase:
    return next(c for c in CASES if c.id == case_id)


def _accepts(expect: Expect, value: float) -> bool:
    return math.isclose(value, expect.value, rel_tol=expect.rel_tol)


def test_marketing_effect_needs_controls() -> None:
    sales = pd.read_csv(DATA / "marketing_spend_sales.csv", parse_dates=["week_start"])
    sales["quarter"] = sales.week_start.dt.quarter
    naive = smf.ols("sales_k ~ marketing_spend_k", sales).fit().params["marketing_spend_k"]
    controlled = (
        smf.ols("sales_k ~ marketing_spend_k + C(region) + C(quarter)", sales)
        .fit()
        .params["marketing_spend_k"]
    )
    expect = _case("growth-marketing-effect-confounded").expect[0]
    assert _accepts(expect, controlled)
    assert not _accepts(expect, naive)


def test_launch_impact_needs_the_trend() -> None:
    tickets = pd.read_csv(DATA / "support_tickets_weekly.csv", parse_dates=["week_start"])
    tickets["week"] = range(len(tickets))
    tickets["after"] = (tickets.week_start >= "2024-06-03").astype(int)
    step = smf.ols("tickets ~ week + after", tickets).fit().params["after"]
    naive = tickets[tickets.after == 1].tickets.mean() - tickets[tickets.after == 0].tickets.mean()
    expect = _case("growth-launch-impact-with-trend").expect[0]
    assert _accepts(expect, step)
    assert not _accepts(expect, naive)


def test_median_lifetime_needs_censoring() -> None:
    subs = pd.read_csv(DATA / "customer_subscriptions.csv", parse_dates=["start_date", "end_date"])
    ended = subs.end_date.notna()
    months = (subs.end_date.fillna(pd.Timestamp("2025-01-01")) - subs.start_date).dt.days / 30.44
    median = KaplanMeierFitter().fit(months, ended).median_survival_time_
    expect = _case("customers-median-lifetime-censored").expect[0]
    assert round(median, 2) == expect.value
    assert not _accepts(expect, months[ended].median())  # ignoring active customers
    assert not _accepts(expect, months.median())


def test_segment_revenue_needs_unique_accounts() -> None:
    orders = pd.read_csv(DATA / "customer_orders.csv")
    accounts = pd.read_csv(DATA / "customer_accounts.csv")
    assert accounts.customer_id.duplicated().sum() == 60
    correct = orders.merge(accounts.drop_duplicates("customer_id"), on="customer_id")
    naive = orders.merge(accounts, on="customer_id")
    by_segment = correct.groupby("segment").amount.sum().round(2)
    sme, retail = _case("customers-revenue-join-duplicates").expect
    assert [by_segment["SME"], by_segment["Retail"]] == [sme.value, retail.value]
    assert not _accepts(sme, naive.groupby("segment").amount.sum()["SME"])


def test_null_ab_test_is_not_significant() -> None:
    ab = pd.read_csv(DATA / "ab_test_no_effect.csv")
    grouped = ab.groupby("variant").converted
    assert (grouped.mean() * 100).round(2).tolist() == [
        e.value for e in _case("customers-ab-test-no-effect").expect
    ]
    _, p_value = proportions_ztest(grouped.sum(), grouped.count())
    assert p_value > 0.3


def test_three_natural_segments() -> None:
    rfm = pd.read_csv(DATA / "customer_rfm.csv")
    scaled = StandardScaler().fit_transform(
        rfm[["days_since_last_order", "orders_last_year", "spend_last_year"]]
    )
    scores = {
        k: silhouette_score(scaled, KMeans(k, n_init=10, random_state=0).fit_predict(scaled))
        for k in range(2, 7)
    }
    assert max(scores, key=lambda k: scores[k]) == 3
