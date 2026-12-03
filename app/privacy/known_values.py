"""At answer time: the values of every personal-data column in the answer's datasets.

These are masked exactly wherever they appear, which catches what text detection misses
in printed tables. Columns come from the upload-time scan stored in each profile
(``column["pii"]``); profiles made before that scan fall back to column names.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import anyio
import duckdb

from app.privacy.columns import entity_from_name
from app.privacy.vault import KnownValue

MAX_VALUES_PER_COLUMN = 5_000


class ParquetSource(Protocol):
    async def get(self, key: str) -> Path: ...


class DatasetLike(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def profile(self) -> dict[str, Any]: ...

    @property
    def parquet_key(self) -> str: ...


def pii_columns(profile: dict[str, Any]) -> dict[str, str]:
    """Column name -> entity type for a dataset profile."""
    out: dict[str, str] = {}
    scanned = bool(profile.get("pii_scanned"))
    for column in profile.get("columns") or []:
        name = str(column.get("name", ""))
        entity = column.get("pii") if scanned else entity_from_name(name)
        if name and isinstance(entity, str):
            out[name] = entity
    return out


async def known_values(
    datasets: Sequence[DatasetLike], source: ParquetSource
) -> dict[str, KnownValue]:
    """Value -> its entity type and source column, across personal-data columns."""
    values: dict[str, KnownValue] = {}
    for dataset in datasets:
        columns = pii_columns(dataset.profile)
        if not columns:
            continue
        path = await source.get(dataset.parquet_key)
        found = await anyio.to_thread.run_sync(_distinct_values, path, columns)
        for value, (entity, column) in found.items():
            values.setdefault(value, KnownValue(entity, f"{dataset.name}.{column}"))
    return values


def distinct_values(
    con: duckdb.DuckDBPyConnection, path: Path, column: str, limit: int
) -> list[str]:
    """Up to ``limit`` distinct non-null values of one Parquet column, as text."""
    quoted = '"' + column.replace('"', '""') + '"'  # identifier quoting; limit is an int
    query = (
        f"SELECT DISTINCT CAST({quoted} AS VARCHAR) FROM read_parquet(?) "  # noqa: S608
        f"WHERE {quoted} IS NOT NULL LIMIT {int(limit)}"
    )
    return [str(value) for (value,) in con.execute(query, [str(path)]).fetchall()]


def _distinct_values(path: Path, columns: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Value -> (entity type, column name)."""
    out: dict[str, tuple[str, str]] = {}
    with duckdb.connect() as con:
        for column, entity in columns.items():
            for value in distinct_values(con, path, column, MAX_VALUES_PER_COLUMN):
                out.setdefault(value, (entity, column))
    return out
