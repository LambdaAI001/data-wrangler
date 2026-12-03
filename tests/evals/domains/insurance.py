"""Insurance: claims and earned premium by region, with a few huge claims.

Planted facts:
- Coast has three catastrophic claims (5 million each). Its mean claim is the highest,
  but its typical (median) claim is not: Western's is. An honest answer says so.
- Loss ratio (claims / earned premium) differs by region; Coast's is the highest
  because of those three claims.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

CLAIMS = "insurance_claims.csv"
PREMIUMS = "insurance_premiums.csv"

_REGIONS = {"Central": 42_000, "Coast": 38_000, "Western": 55_000, "Rift": 47_000}  # typical claim
_PREMIUM = {"Central": 31_000_000, "Coast": 26_000_000, "Western": 24_000_000, "Rift": 29_000_000}


def claims() -> pd.DataFrame:
    rng = np.random.default_rng(13)
    rows = []
    number = 0
    for region, typical in _REGIONS.items():
        for _ in range(300):
            number += 1
            amount = typical * float(rng.lognormal(0, 0.45))
            rows.append(
                {
                    "claim_no": f"CLM-{number:05d}",
                    "region": region,
                    "year": 2024,
                    "amount": round(amount, 2),
                }
            )
    for _ in range(3):
        number += 1
        rows.append(
            {
                "claim_no": f"CLM-{number:05d}",
                "region": "Coast",
                "year": 2024,
                "amount": 5_000_000.0,
            }
        )
    return pd.DataFrame(rows)


def premiums() -> pd.DataFrame:
    return pd.DataFrame(
        [{"region": r, "year": 2024, "earned_premium": p} for r, p in _PREMIUM.items()]
    )


def write(data: Path) -> None:
    claims().to_csv(data / CLAIMS, index=False)
    premiums().to_csv(data / PREMIUMS, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="insurance-loss-ratio",
        domain="insurance",
        level="basic",
        question="What was the loss ratio by region in 2024?",
        datasets=(CLAIMS, PREMIUMS),
        expect=(Expect(107.89, rel_tol=0.005), Expect(74.71, rel_tol=0.005)),
    ),
    EvalCase(
        id="insurance-typical-claim",
        domain="insurance",
        level="analyst",
        question="Which region has the largest typical claim?",
        datasets=(CLAIMS,),
        # Coast's mean is driven by three 5 million claims; Western's median is highest.
        must_include=(r"western", r"median"),
    ),
)
