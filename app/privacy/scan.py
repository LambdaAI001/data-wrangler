"""Upload-time scan: mark the personal-data columns of a new dataset in its profile.

Adds ``column["pii"] = <entity type>`` to each such column and ``pii_scanned = True`` to
the profile, so the web app can label them and answers can mask their values. Tables Bella
saves (app.services.saved_tables) are scanned the same way, and also by lineage: a column
holding the values of a personal-data column it was derived from keeps that column's type.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio
import duckdb

from app.privacy.columns import (
    SAMPLE_VALUES,
    entity_from_known,
    entity_from_name,
    entity_from_values,
)
from app.privacy.detector import PiiDetector
from app.privacy.known_values import distinct_values

_TEXT_DTYPES = ("object", "str", "string")


def scan_profile(
    detector: PiiDetector | None,
    parquet_path: Path,
    profile: dict[str, Any],
    known: Mapping[str, str] | None = None,
) -> None:
    """Classify the profile's columns in place (CPU-bound: run in a thread).

    ``known`` maps values of personal-data columns the table was derived from to their
    entity type (lineage). Without a detector only names and lineage are used.
    """
    with duckdb.connect() as con:
        for column in profile.get("columns") or []:
            name = str(column.get("name", ""))
            entity = entity_from_name(name)
            if entity is None and (known or detector is not None):
                # Lineage first: values copied from a personal-data column, of any type.
                values = distinct_values(con, parquet_path, name, SAMPLE_VALUES)
                if known:
                    entity = entity_from_known(values, known)
                text = str(column.get("dtype", "")).lower().startswith(_TEXT_DTYPES)
                if entity is None and detector is not None and text:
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
