"""Generate the synthetic evaluation datasets. Deterministic; run once and commit.

    uv run python -m tests.evals.make_data

Each dataset hides a trap a careless analyst (or model) falls into; the cases in
``cases.py`` ask questions whose correct answer requires avoiding it.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from tests.evals.cases import DOMAINS

DATA = Path(__file__).with_name("data")


def regional_sales() -> pd.DataFrame:
    """Sales by region and year, with a 'Total' row per year and a suppressed value."""
    base = {"North": 1200, "South": 950, "East": 780, "West": 1430}
    growth = {"North": 1.06, "South": 1.11, "East": 1.02, "West": 1.04}
    rows: list[dict[str, object]] = []
    for year in range(2020, 2024):
        values = {r: round(base[r] * growth[r] ** (year - 2020)) for r in base}
        for region, value in values.items():
            shown: object = value
            if region == "East" and year == 2023:
                shown = ".."  # suppressed: must be excluded, not summed as zero or guessed
            rows.append({"region": region, "year": year, "sales": shown})
        rows.append({"region": "Total", "year": year, "sales": sum(values.values())})
    return pd.DataFrame(rows)


def employment() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "city": ["Zürich", "Malmö", "São Paulo", "Kraków", "Reykjavík"],
            "employed": [412_300, 198_450, 6_120_800, 455_900, 87_640],
        }
    )


def inventory() -> dict[str, pd.DataFrame]:
    warehouse_a = pd.DataFrame({"product": ["P-100", "P-200", "P-300"], "units": [340, 1_250, 75]})
    warehouse_b = pd.DataFrame({"product": ["P-100", "P-200", "P-400"], "units": [90, 615, 2_010]})
    notes = pd.DataFrame({"note": ["Counts taken on 1 March.", "P-400 is discontinued."]})
    return {"Warehouse A": warehouse_a, "Warehouse B": warehouse_b, "Notes": notes}


def prices() -> pd.DataFrame:
    """Prices with no currency anywhere: the answer must not invent one."""
    return pd.DataFrame(
        {
            "product": ["Kettle", "Toaster", "Blender", "Mixer", "Juicer"],
            "price": [34.5, 41.0, 89.99, 129.0, 64.25],
        }
    )


def big_events() -> pd.DataFrame:
    """Large enough to be marked 'sql() only' when the eval lowers the threshold."""
    rng = np.random.default_rng(42)
    n = 200_000
    return pd.DataFrame(
        {
            "event_id": np.arange(n),
            "category": rng.choice(
                ["alpha", "beta", "gamma", "delta"], size=n, p=[0.4, 0.3, 0.2, 0.1]
            ),
            "amount": rng.integers(1, 100, size=n),
        }
    )


def main() -> None:
    DATA.mkdir(exist_ok=True)
    regional_sales().to_csv(DATA / "regional_sales.csv", index=False)
    employment().to_csv(DATA / "employment.csv", index=False, encoding="latin-1")
    with pd.ExcelWriter(DATA / "inventory.xlsx", engine="openpyxl") as writer:
        for sheet, frame in inventory().items():
            frame.to_excel(writer, sheet_name=sheet, index=False)
    prices().to_csv(DATA / "prices.csv", index=False)
    big_events().to_parquet(DATA / "events.parquet", index=False)
    for domain in DOMAINS:
        domain.write(DATA)
    print(f"wrote {sorted(p.name for p in DATA.iterdir())}")


if __name__ == "__main__":
    main()
