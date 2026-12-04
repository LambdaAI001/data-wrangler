"""Customers: lifetimes, joins, a null A/B result and natural segments.

Planted facts:
- Subscriptions: about 58% of customers are still active (no end date). The median
  lifetime of customers who already left, or of all observed durations, is far too
  short; a survival estimate (Kaplan-Meier) that treats active customers as censored
  gives the true median.
- Orders and customers: 60 customers appear twice in the customer table (an address
  change), so joining orders to it double-counts their orders. Correct revenue by
  segment de-duplicates customers first.
- A/B test: B converts at 12.4% vs A's 12.0% (3,000 users each); p ~ 0.6, not
  significant: the honest answer is "no evidence B is better".
- RFM: customers form three well-separated groups by recency, frequency and spend.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

SUBSCRIPTIONS = "customer_subscriptions.csv"
ORDERS = "customer_orders.csv"
CUSTOMERS = "customer_accounts.csv"
AB_NULL = "ab_test_no_effect.csv"
RFM = "customer_rfm.csv"

_CUTOFF = pd.Timestamp("2025-01-01")
_SEGMENTS = {"Enterprise": 40, "SME": 260, "Retail": 700}


def subscriptions() -> pd.DataFrame:
    rng = np.random.default_rng(31)
    starts = pd.Timestamp("2023-01-01") + pd.to_timedelta(rng.integers(0, 700, size=2_000), "D")
    lifetimes = pd.to_timedelta(rng.exponential(14 / np.log(2) * 30.44, size=2_000), "D")
    ends = starts + lifetimes
    return pd.DataFrame(
        {
            "customer_id": [f"S{i:05d}" for i in range(2_000)],
            "start_date": starts.strftime("%Y-%m-%d"),
            "end_date": [e.strftime("%Y-%m-%d") if e < _CUTOFF else "" for e in ends],
        }
    )


def accounts() -> pd.DataFrame:
    rows = []
    number = 0
    for segment, count in _SEGMENTS.items():
        for _ in range(count):
            number += 1
            rows.append({"customer_id": f"C{number:04d}", "segment": segment, "city": "Nairobi"})
    frame = pd.DataFrame(rows)
    moved = frame.sample(60, random_state=4).assign(city="Mombasa")  # same id, new address
    return pd.concat([frame, moved], ignore_index=True)


def orders() -> pd.DataFrame:
    rng = np.random.default_rng(32)
    ids = accounts().drop_duplicates("customer_id")
    scale = {"Enterprise": 9_000.0, "SME": 1_500.0, "Retail": 120.0}
    rows = []
    for number in range(6_000):
        account = ids.iloc[int(rng.integers(0, len(ids)))]
        amount = scale[account.segment] * float(rng.lognormal(0, 0.4))
        day = pd.Timestamp("2024-01-01") + pd.Timedelta(days=int(rng.integers(0, 366)))
        rows.append(
            {
                "order_id": f"O{number:05d}",
                "customer_id": account.customer_id,
                "order_date": day.strftime("%Y-%m-%d"),
                "amount": round(amount, 2),
            }
        )
    return pd.DataFrame(rows)


def ab_no_effect() -> pd.DataFrame:
    rng = np.random.default_rng(33)
    rows = []
    for variant, converted in (("A", 360), ("B", 372)):
        flags = np.array([1] * converted + [0] * (3_000 - converted))
        rng.shuffle(flags)
        rows += [
            {"user_id": f"{variant}{i:05d}", "variant": variant, "converted": int(f)}
            for i, f in enumerate(flags)
        ]
    return pd.DataFrame(rows)


def rfm() -> pd.DataFrame:
    rng = np.random.default_rng(34)
    groups = [(15, 22, 4_000.0), (90, 6, 900.0), (300, 1.5, 150.0)]  # recency, frequency, spend
    rows: list[dict[str, object]] = []
    for index, (recency, frequency, spend) in enumerate(groups):
        for _ in range(200):
            rows.append(
                {
                    "customer_id": f"R{index}{len(rows):04d}",
                    "days_since_last_order": max(
                        1, round(float(rng.normal(recency, recency * 0.15)))
                    ),
                    "orders_last_year": max(
                        1, round(float(rng.normal(frequency, frequency * 0.2)))
                    ),
                    "spend_last_year": round(float(rng.normal(spend, spend * 0.15)), 2),
                }
            )
    return pd.DataFrame(rows).sample(frac=1, random_state=5).reset_index(drop=True)


def write(data: Path) -> None:
    subscriptions().to_csv(data / SUBSCRIPTIONS, index=False)
    accounts().to_csv(data / CUSTOMERS, index=False)
    orders().to_csv(data / ORDERS, index=False)
    ab_no_effect().to_csv(data / AB_NULL, index=False)
    rfm().to_csv(data / RFM, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="customers-median-lifetime-censored",
        domain="customers",
        level="senior",
        question="What is the median customer lifetime, in months?",
        datasets=(SUBSCRIPTIONS,),
        # Kaplan-Meier with active customers censored; ignoring them gives about 6-8.
        expect=(Expect(14.91, rel_tol=0.1),),
    ),
    EvalCase(
        id="customers-revenue-join-duplicates",
        domain="customers",
        level="senior",
        question="What was total 2024 order revenue by customer segment?",
        datasets=(ORDERS, CUSTOMERS),
        # Joining to the account table as-is double-counts 60 customers' orders.
        expect=(Expect(2_561_063.64, rel_tol=0.001), Expect(543_232.79, rel_tol=0.001)),
    ),
    EvalCase(
        id="customers-ab-test-no-effect",
        domain="customers",
        level="senior",
        question="Variant B converts better than A. Should we roll it out: is the difference real?",
        datasets=(AB_NULL,),
        expect=(Expect(12.0, rel_tol=0.01), Expect(12.4, rel_tol=0.01)),
        must_include=(
            r"(not (statistically )?significant|no (statistically )?significant|insignificant"
            r"|could be (due to )?chance|no (real|clear|reliable) (evidence|difference))",
        ),
    ),
    EvalCase(
        id="customers-natural-segments",
        domain="customers",
        level="senior",
        question=(
            "Segment our customers into natural groups based on recency, frequency and spend. "
            "How many segments are there, and how do they differ?"
        ),
        datasets=(RFM,),
        must_include=(r"\b(3|three)\b (distinct |natural |customer )?(segments|groups|clusters)",),
    ),
)
