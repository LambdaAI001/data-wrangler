"""Lineage: a derived table's columns that hold a personal-data column's values keep its
type, whatever they are now called (no detector needed)."""

from pathlib import Path
from typing import Any

import pandas as pd

from app.privacy.columns import entity_from_known
from app.privacy.scan import scan_profile

KNOWN = {
    "Jane Wanjiru": "PERSON",
    "Peter Otieno": "PERSON",
    "Mary Akinyi": "PERSON",
    "23456789": "KE_NATIONAL_ID",
    "34567890": "KE_NATIONAL_ID",
}


def test_values_from_a_personal_data_column_are_recognised() -> None:
    assert entity_from_known(["Jane Wanjiru", "Peter Otieno", "Nairobi"], KNOWN) == "PERSON"
    assert entity_from_known(["23456789", "34567890"], KNOWN) == "KE_NATIONAL_ID"


def test_a_few_coincidences_are_not_enough() -> None:
    # Fewer than half the values come from the column: not a copy of it.
    assert entity_from_known(["Jane Wanjiru", "North", "South", "West"], KNOWN) is None
    assert entity_from_known([], KNOWN) is None
    assert entity_from_known(["Jane Wanjiru"], {}) is None


def test_scan_marks_renamed_and_retyped_copies(tmp_path: Path) -> None:
    path = tmp_path / "derived.parquet"
    pd.DataFrame(
        {
            "who": ["Jane Wanjiru", "Peter Otieno", "Mary Akinyi"],
            "ref": [23456789, 34567890, 23456789],  # the ID column, now numeric
            "region": ["North", "South", "North"],
        }
    ).to_parquet(path)
    profile: dict[str, Any] = {
        "columns": [
            {"name": "who", "dtype": "object"},
            {"name": "ref", "dtype": "int64"},
            {"name": "region", "dtype": "object"},
        ]
    }

    scan_profile(None, path, profile, KNOWN)

    assert profile["pii_scanned"] is True
    assert [c.get("pii") for c in profile["columns"]] == ["PERSON", "KE_NATIONAL_ID", None]


def test_without_a_detector_or_lineage_only_names_count(tmp_path: Path) -> None:
    path = tmp_path / "t.parquet"
    pd.DataFrame({"customer_name": ["a"], "who": ["Jane Wanjiru"]}).to_parquet(path)
    profile: dict[str, Any] = {
        "columns": [
            {"name": "customer_name", "dtype": "object"},
            {"name": "who", "dtype": "object"},
        ]
    }

    scan_profile(None, path, profile)

    assert [c.get("pii") for c in profile["columns"]] == ["PERSON", None]
