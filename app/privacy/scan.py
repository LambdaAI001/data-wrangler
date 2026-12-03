"""Upload-time scan: mark the personal-data columns of a new dataset in its profile.

Adds ``column["pii"] = <entity type>`` to each such column and ``pii_scanned = True`` to
the profile, so the web app can label them and answers can mask their values.
"""

from pathlib import Path
from typing import Any

import anyio
import duckdb

from app.privacy.columns import SAMPLE_VALUES, entity_from_name, entity_from_values
from app.privacy.detector import PiiDetector
from app.privacy.known_values import distinct_values

_TEXT_DTYPES = ("object", "str", "string")


def scan_profile(detector: PiiDetector, parquet_path: Path, profile: dict[str, Any]) -> None:
    """Classify the profile's columns in place (CPU-bound: run in a thread)."""
    with duckdb.connect() as con:
        for column in profile.get("columns") or []:
            name = str(column.get("name", ""))
            entity = entity_from_name(name)
            if entity is None and str(column.get("dtype", "")).lower().startswith(_TEXT_DTYPES):
                values = distinct_values(con, parquet_path, name, SAMPLE_VALUES)
                entity = entity_from_values(detector, name, values)
            if entity is not None:
                column["pii"] = entity
            else:
                column.pop("pii", None)
    profile["pii_scanned"] = True


async def scan_if_enabled(
    detector: PiiDetector | None, parquet_path: Path, profile: dict[str, Any]
) -> None:
    """Scan when a detector is loaded; otherwise answers fall back to column names."""
    if detector is not None:
        await anyio.to_thread.run_sync(scan_profile, detector, parquet_path, profile)
