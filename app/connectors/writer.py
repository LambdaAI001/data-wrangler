"""Streaming query results into one Parquet file without holding them in memory."""

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from app.services.ingestion import unique_names
from app.services.profiling import sql_literal


def write_parquet(
    batches: Iterable[tuple[list[str], list[tuple[Any, ...]]]],
    output: Path,
    workdir: Path,
) -> int:
    """Write the batches to ``output``; returns the row count.

    Each batch becomes a small Parquet part with its own inferred types (a column that is
    all NULL in one batch and numeric in the next is fine); DuckDB then merges the parts,
    reconciling types, into the final file.
    """
    parts = workdir / "parts"
    parts.mkdir()
    rows = 0
    names: list[str] | None = None
    for index, (columns, batch) in enumerate(batches):
        names = names or unique_names(columns)
        table = pa.Table.from_pylist([dict(zip(names, row, strict=True)) for row in batch])
        pq.write_table(table, parts / f"part-{index:06d}.parquet")
        rows += len(batch)
    if names is None:
        raise ValueError("The query returned no rows.")

    with duckdb.connect(config={"memory_limit": "512MB", "threads": 2}) as con:
        pattern = sql_literal(parts / "*.parquet")
        con.execute(
            f"COPY (SELECT * FROM read_parquet({pattern}, union_by_name = true)) "  # noqa: S608
            f"TO {sql_literal(output)} (FORMAT parquet, COMPRESSION zstd)"
        )
    return rows
