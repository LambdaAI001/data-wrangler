"""Operations: two years of daily demand with trend, weekly and yearly seasonality.

Planted facts:
- Saturday is the busiest day (+30%), Sunday the quietest (-40%).
- December runs about 25% above the rest of the year; demand grows about 0.1 units a day.
- 12-18 August 2024 was recorded as zero (a system outage), not real demand.
- The expected total for 1-28 January 2025 follows from the same pattern (forecast case).
"""

import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

DEMAND = "ops_daily_demand.csv"

_START = date(2023, 1, 1)
_WEEKDAY = {5: 1.30, 6: 0.60}  # Saturday, Sunday; other days 1.0
_OUTAGE = (date(2024, 8, 12), date(2024, 8, 18))


def expected(day: date) -> float:
    """The demand the process generates on ``day``, before noise."""
    trend = 200 + 0.1 * (day - _START).days
    seasonal = (
        1.25
        if day.month == 12
        else 1.0 + 0.05 * math.sin(2 * math.pi * day.timetuple().tm_yday / 365)
    )
    return trend * seasonal * _WEEKDAY.get(day.weekday(), 1.0)


def demand() -> pd.DataFrame:
    rng = np.random.default_rng(11)
    rows = []
    day = _START
    while day <= date(2024, 12, 31):
        units = round(expected(day) * float(rng.normal(1.0, 0.05)))
        if _OUTAGE[0] <= day <= _OUTAGE[1]:
            units = 0
        rows.append({"date": day.isoformat(), "units": units})
        day += timedelta(days=1)
    return pd.DataFrame(rows)


def january_2025_expected_total() -> float:
    return sum(expected(date(2025, 1, d)) for d in range(1, 29))


def write(data: Path) -> None:
    demand().to_csv(data / DEMAND, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="ops-busiest-weekday",
        domain="operations",
        level="basic",
        question="Which day of the week has the highest average demand?",
        datasets=(DEMAND,),
        must_include=(r"saturday",),
    ),
    EvalCase(
        id="ops-data-quality",
        domain="operations",
        level="analyst",
        question="Before we analyse it: is there anything wrong with this demand data?",
        datasets=(DEMAND,),
        must_include=(r"(zero|\b0\b)", r"(august|2024-08)"),
    ),
    EvalCase(
        id="ops-forecast-january",
        domain="operations",
        level="senior",
        question="Forecast total demand for 1-28 January 2025, and explain your method.",
        datasets=(DEMAND,),
        expect=(Expect(7_667.1, rel_tol=0.10),),
    ),
)
