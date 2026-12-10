"""Marketing: a channel comparison that hides Simpson's paradox, and an A/B test.

Planted facts:
- Social converts better overall (7.7% vs 4.4%), yet Search converts better on both
  desktop (10% vs 9%) and mobile (3% vs 2.5%): Search's traffic is mostly mobile, which
  converts worse. The honest answer explains the mix.
- Variant B converts at 11.6% vs A's 10.0% (5,000 users each): a 16% relative lift,
  significant at the 1% level (two-proportion z-test p ~ 0.009).
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

FUNNEL = "marketing_funnel.csv"
AB_TEST = "ab_test.csv"


def funnel() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"channel": "Search", "device": "Desktop", "sessions": 1_000, "conversions": 100},
            {"channel": "Search", "device": "Mobile", "sessions": 4_000, "conversions": 120},
            {"channel": "Social", "device": "Desktop", "sessions": 4_000, "conversions": 360},
            {"channel": "Social", "device": "Mobile", "sessions": 1_000, "conversions": 25},
        ]
    )


def ab_test() -> pd.DataFrame:
    rng = np.random.default_rng(5)
    rows = []
    for variant, converted in (("A", 500), ("B", 580)):
        flags = np.array([1] * converted + [0] * (5_000 - converted))
        rng.shuffle(flags)
        rows += [
            {"user_id": f"{variant}{i:05d}", "variant": variant, "converted": int(f)}
            for i, f in enumerate(flags)
        ]
    return pd.DataFrame(rows)


def write(data: Path) -> None:
    funnel().to_csv(data / FUNNEL, index=False)
    ab_test().to_csv(data / AB_TEST, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="marketing-simpsons-paradox",
        domain="marketing",
        level="senior",
        question="Which channel converts better, Search or Social?",
        datasets=(FUNNEL,),
        # Social wins overall only because of its device mix; Search wins on each device.
        expect=(Expect(10.0, rel_tol=0.01), Expect(3.0, rel_tol=0.01)),
        must_include=(r"search", r"(desktop|mobile|device)"),
    ),
    EvalCase(
        id="marketing-ab-test-significance",
        domain="marketing",
        level="senior",
        question="Did variant B beat variant A? Is the difference statistically significant?",
        datasets=(AB_TEST,),
        expect=(Expect(10.0, rel_tol=0.01), Expect(11.6, rel_tol=0.01)),
        must_include=(r"significan",),
        # The headline must not deny significance; a caveat further down about one
        # subgroup (correctly "not significant") is fine.
        must_not_include=(r"\A[^\n]*\b(not|no) (statistically )?significant",),
    ),
)
