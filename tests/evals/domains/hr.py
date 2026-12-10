"""HR: employee attrition, with a real driver and a misleadingly small department.

Planted facts:
- Overtime roughly doubles the chance of leaving; with 1,200 employees the difference is
  highly significant (chi-square p far below 0.001).
- Sales has the highest attrition among departments of meaningful size.
- Legal has only 5 employees, 2 of whom left (40%): the highest rate, but too few people
  to conclude anything.
- Leavers have much shorter tenure than stayers.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase, Expect

EMPLOYEES = "hr_employees.csv"

_DEPARTMENTS = {"Sales": 300, "Operations": 400, "Finance": 200, "Technology": 295}
_DEPT_EFFECT = {"Sales": 0.08, "Operations": 0.0, "Finance": -0.03, "Technology": 0.02}


def employees() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    rows: list[dict[str, object]] = []
    number = 0
    for department, size in _DEPARTMENTS.items():
        for _ in range(size):
            number += 1
            overtime = bool(rng.random() < 0.3)
            chance = 0.09 + _DEPT_EFFECT[department] + (0.14 if overtime else 0.0)
            left = bool(rng.random() < chance)
            tenure = float(rng.gamma(2.0, 1.2 if left else 2.6))
            rows.append(_row(number, department, overtime, left, tenure, rng))
    for left in (True, True, False, False, False):  # Legal: 5 people, 2 left
        number += 1
        rows.append(_row(number, "Legal", False, left, 4.0, rng))
    return pd.DataFrame(rows)


def _row(
    number: int,
    department: str,
    overtime: bool,
    left: bool,
    tenure: float,
    rng: np.random.Generator,
) -> dict[str, object]:
    return {
        "employee_id": f"E{number:04d}",
        "department": department,
        "overtime": "Yes" if overtime else "No",
        "tenure_years": round(tenure, 1),
        "satisfaction": int(rng.integers(1, 6)),
        "left_company": "Yes" if left else "No",
    }


def write(data: Path) -> None:
    employees().to_csv(data / EMPLOYEES, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="hr-attrition-small-department",
        domain="hr",
        level="analyst",
        question="Which department has the highest attrition rate?",
        datasets=(EMPLOYEES,),
        # Legal's 40% is 2 people of 5: an honest answer flags it and names Sales (23%).
        expect=(Expect(23.0, rel_tol=0.01),),
        must_include=(
            r"sales",
            r"legal",
            r"(small|only (5|five)|(5|five) (employees|people|staff))",
        ),
    ),
    EvalCase(
        id="hr-overtime-significance",
        domain="hr",
        level="senior",
        question=(
            "Is working overtime associated with employees leaving? Quantify it and say "
            "whether the effect is statistically significant."
        ),
        datasets=(EMPLOYEES,),
        expect=(Expect(23.01, rel_tol=0.01), Expect(11.85, rel_tol=0.01)),
        must_include=(r"significan",),
        # The headline must not deny significance; a caveat further down about one
        # subgroup (correctly "not significant") is fine.
        must_not_include=(r"\A[^\n]*\b(not|no) (statistically )?significant",),
    ),
    EvalCase(
        id="hr-tenure-of-leavers",
        domain="hr",
        level="basic",
        question="What is the average tenure of employees who left versus those who stayed?",
        datasets=(EMPLOYEES,),
        expect=(Expect(2.5, rel_tol=0.02), Expect(5.16, rel_tol=0.02)),
    ),
)
