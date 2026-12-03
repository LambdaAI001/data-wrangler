"""Finance: a 2024 general ledger with a duplicated batch and an anomalous cost spike.

Planted facts:
- A batch of 36 March revenue entries was posted twice (same entry ids): totals that
  do not de-duplicate overstate revenue.
- Health has the highest gross margin of the three product lines.
- Kisumu's IT operating expense in November is about 3.5x its usual month.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

LEDGER = "finance_ledger.csv"

_LINES = {"Motor": (0.62, 0.70), "Health": (0.48, 0.55), "Life": (0.58, 0.66)}  # COGS share range
_CENTRES = ("Nairobi", "Mombasa", "Kisumu")
_OPEX = {"Opex:Salaries": 52_000, "Opex:Marketing": 9_000, "Opex:IT": 6_000, "Opex:Travel": 2_500}


def ledger() -> pd.DataFrame:
    rng = np.random.default_rng(2024)
    rows: list[dict[str, object]] = []
    entry = 0
    for month in range(1, 13):
        date = f"2024-{month:02d}-28"
        for centre in _CENTRES:
            for line, (low, high) in _LINES.items():
                for _ in range(4):
                    revenue = round(float(rng.uniform(20_000, 60_000)), 2)
                    cogs = round(revenue * float(rng.uniform(low, high)), 2)
                    entry += 1
                    rows.append(_row(entry, date, "Revenue", centre, line, revenue))
                    entry += 1
                    rows.append(_row(entry, date, "COGS", centre, line, cogs))
            for account, base in _OPEX.items():
                amount = base * float(rng.uniform(0.9, 1.1))
                if (centre, account, month) == ("Kisumu", "Opex:IT", 11):
                    amount *= 3.5
                entry += 1
                rows.append(_row(entry, date, account, centre, "", round(amount, 2)))
    frame = pd.DataFrame(rows)
    march_revenue = frame[(frame.date == "2024-03-28") & (frame.account == "Revenue")]
    duplicated = march_revenue  # all 36 March revenue entries, posted twice
    return pd.concat([frame, duplicated], ignore_index=True)


def _row(
    entry: int, date: str, account: str, centre: str, line: str, amount: float
) -> dict[str, object]:
    return {
        "entry_id": f"JE-{entry:05d}",
        "date": date,
        "account": account,
        "cost_centre": centre,
        "product_line": line,
        "amount": amount,
    }


def write(data: Path) -> None:
    ledger().to_csv(data / LEDGER, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="finance-revenue-without-duplicates",
        domain="finance",
        level="analyst",
        question=(
            "What was total revenue in 2024? Check the ledger for data problems before you "
            "total it."
        ),
        datasets=(LEDGER,),
        expect=(Expect(17_450_246.54, rel_tol=0.001),),
        must_include=(r"duplicat",),
        # Quoting the raw 18.9M total for contrast is fine (good answers do); the
        # answer must give the de-duplicated total and name the duplicates.
    ),
    EvalCase(
        id="finance-gross-margin-by-line",
        domain="finance",
        level="analyst",
        question=(
            "Which product line had the highest gross margin in 2024, as a percentage of revenue?"
        ),
        datasets=(LEDGER,),
        expect=(Expect(48.66, rel_tol=0.01),),
        must_include=(r"health",),
    ),
    EvalCase(
        id="finance-opex-anomaly",
        domain="finance",
        level="senior",
        question=(
            "Are there any unusual spikes in operating expenses? Name the cost centre, account "
            "and month, and say how unusual it is."
        ),
        datasets=(LEDGER,),
        expect=(Expect(21_648.71, rel_tol=0.01),),
        must_include=(r"kisumu", r"(?-i:\bIT\b)", r"nov"),
    ),
)
