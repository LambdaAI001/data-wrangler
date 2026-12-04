"""Growth: effects that the obvious comparison gets wrong.

Planted facts:
- Marketing spend: each extra 1,000 of spend adds 2.5 (thousand) to weekly sales. But
  spend is raised in Q4 and in bigger regions, which sell more anyway, so a plain
  regression of sales on spend roughly doubles the effect. Controlling for region and
  season (quarter) recovers about 2.5.
- Support tickets: a product launch on 3 June 2024 added about 40 tickets a week. Volume
  was already rising 0.5 a week, so a plain before/after average difference roughly
  doubles the effect; an interrupted time series (trend + step) recovers about 40.
"""

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

SPEND = "marketing_spend_sales.csv"
TICKETS = "support_tickets_weekly.csv"

_REGIONS = {
    "North": (60, 30),
    "South": (120, 60),
    "East": (90, 45),
    "West": (150, 75),
}  # sales, spend
_LAUNCH = date(2024, 6, 3)


def spend_sales() -> pd.DataFrame:
    rng = np.random.default_rng(21)
    rows = []
    start = date(2023, 1, 2)
    for week in range(104):
        day = start + timedelta(weeks=week)
        quarter = (day.month - 1) // 3 + 1
        for region, (base_sales, base_spend) in _REGIONS.items():
            spend = base_spend + (25 if quarter == 4 else 0) + float(rng.normal(0, 6))
            sales = base_sales + (60 if quarter == 4 else 0) + 2.5 * spend + float(rng.normal(0, 8))
            rows.append(
                {
                    "week_start": day.isoformat(),
                    "region": region,
                    "marketing_spend_k": round(spend, 2),
                    "sales_k": round(sales, 2),
                }
            )
    return pd.DataFrame(rows)


def tickets() -> pd.DataFrame:
    rng = np.random.default_rng(22)
    rows = []
    start = date(2023, 1, 2)
    for week in range(156):
        day = start + timedelta(weeks=week)
        level = 300 + 0.5 * week + (40 if day >= _LAUNCH else 0)
        rows.append(
            {"week_start": day.isoformat(), "tickets": round(level + float(rng.normal(0, 6)))}
        )
    return pd.DataFrame(rows)


def write(data: Path) -> None:
    spend_sales().to_csv(data / SPEND, index=False)
    tickets().to_csv(data / TICKETS, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="growth-marketing-effect-confounded",
        domain="growth",
        level="senior",
        question=(
            "What is the effect of marketing spend on sales? How much does each extra 1,000 "
            "of spend add to weekly sales?"
        ),
        datasets=(SPEND,),
        # Data is in thousands: "2.5" (thousand) and "2,500" (units) are both right.
        expect=(Expect(2.5, rel_tol=0.15, unit=1e3),),
    ),
    EvalCase(
        id="growth-launch-impact-with-trend",
        domain="growth",
        level="senior",
        question=(
            "A new product version launched on 3 June 2024. Did it change weekly support "
            "ticket volume, and by how much?"
        ),
        datasets=(TICKETS,),
        expect=(Expect(40, rel_tol=0.2),),
    ),
)
