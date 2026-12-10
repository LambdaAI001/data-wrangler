"""Retail: weekly prices and units for three products, with a known price elasticity.

Planted fact: for Product X, units follow price^-1.3 (log-log elasticity -1.3) with
noise, so a log-log regression recovers about -1.3. Products Y and Z are less elastic.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.model import EvalCase

PRICES = "retail_price_units.csv"

_PRODUCTS = {
    "Product X": (-1.3, 50.0, 4_000.0),
    "Product Y": (-0.6, 120.0, 900.0),
    "Product Z": (-0.9, 20.0, 9_000.0),
}


def price_units() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    rows = []
    for product, (elasticity, base_price, base_units) in _PRODUCTS.items():
        for week in range(1, 105):
            price = base_price * float(rng.uniform(0.75, 1.25))
            units = base_units * (price / base_price) ** elasticity * float(rng.lognormal(0, 0.05))
            rows.append(
                {"week": week, "product": product, "price": round(price, 2), "units": round(units)}
            )
    return pd.DataFrame(rows)


def write(data: Path) -> None:
    price_units().to_csv(data / PRICES, index=False)


CASES: tuple[EvalCase, ...] = (
    EvalCase(
        id="retail-price-elasticity",
        domain="retail",
        level="senior",
        question="Estimate the price elasticity of demand for Product X.",
        datasets=(PRICES,),
        # |elasticity| 1.25-1.32, at any precision ("1.278" counts).
        must_include=(r"elastic", r"(?<![\d.])1\.(2[5-9]|3[0-2])\d*|(?<![\d.])1\.3(?!\d)"),
    ),
    EvalCase(
        id="retail-most-price-sensitive",
        domain="retail",
        level="analyst",
        question="Which product's demand is most sensitive to its price?",
        datasets=(PRICES,),
        must_include=(r"product x",),
    ),
)
