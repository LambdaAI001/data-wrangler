"""Profiling a Parquet table with DuckDB: what the agent reads in ``describe_dataset``.

Columns (pandas dtype, nulls, distinct counts, mostly-numeric text), a numeric summary
like pandas ``describe()``, and sample rows. Statistics are exact for small tables and
approximate for large ones. Output is JSON-safe (no NaN or infinity).

SQL here is built only from identifiers and paths escaped by ``ident``/``sql_literal`` and
from integers, never from user-supplied SQL (hence the S608 exemption in pyproject).
"""

import json
import math
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

_NUMERIC_TYPES = (
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "FLOAT",
    "DOUBLE",
    "DECIMAL",
)


def profile_parquet(
    con: duckdb.DuckDBPyConnection, path: Path, sample_rows: int, exact_max_rows: int
) -> dict[str, Any]:
    """Summarise a Parquet file for ``describe_dataset``. JSON-safe (no NaN or infinity).

    ``dtype`` is the pandas dtype the agent will see after loading the file.
    """
    con.execute(f"CREATE OR REPLACE VIEW t AS SELECT * FROM read_parquet({sql_literal(path)})")
    described = [(row[0], str(row[1])) for row in con.execute("DESCRIBE t").fetchall()]
    pandas_dtypes = pq.read_schema(path).empty_table().to_pandas().dtypes
    (row_count,) = con.execute("SELECT count(*) FROM t").fetchall()[0]
    exact = row_count <= exact_max_rows

    aggregates = []
    for index, (name, sql_type) in enumerate(described):
        quoted = ident(name)
        distinct = f"count(DISTINCT {quoted})" if exact else f"approx_count_distinct({quoted})"
        aggregates += [f"count({quoted}) AS n{index}", f"{distinct} AS u{index}"]
        if sql_type == "VARCHAR":
            aggregates.append(f"count(TRY_CAST({quoted} AS DOUBLE)) AS d{index}")
    stats = dict(
        zip(
            [part.rsplit(" AS ", 1)[1] for part in aggregates],
            con.execute(f"SELECT {', '.join(aggregates)} FROM t").fetchall()[0],
            strict=True,
        )
    )

    columns = []
    numeric_summary: dict[str, Any] = {}
    for index, (name, sql_type) in enumerate(described):
        non_null = int(stats[f"n{index}"])
        column: dict[str, Any] = {
            "name": name,
            "dtype": str(pandas_dtypes[name]),
            "null_count": row_count - non_null,
            "unique_count": int(stats[f"u{index}"]),
        }
        if not exact:
            column["unique_count_approximate"] = True
        if sql_type == "VARCHAR" and non_null:
            column.update(_numeric_text_hint(con, name, non_null, int(stats[f"d{index}"])))
        if sql_type.startswith(_NUMERIC_TYPES) and non_null:
            numeric_summary[name] = _describe_numeric(con, name, exact)
        columns.append(column)

    sample = (
        _records_json(con.execute(f"SELECT * FROM t LIMIT {int(sample_rows)}").df())
        if sample_rows
        else []
    )
    profile: dict[str, Any] = _finite(
        {
            "row_count": row_count,
            "column_count": len(described),
            "columns": columns,
            "sample_rows": sample,
            "numeric_summary": numeric_summary,
        }
    )
    return profile


def _numeric_text_hint(
    con: duckdb.DuckDBPyConnection, name: str, non_null: int, numeric: int
) -> dict[str, Any]:
    """Flag text columns that are mostly numbers, and show the values that are not.

    This is how the agent learns that a column needs ``pd.to_numeric(errors="coerce")``
    and which codes (``..``, ``C``) it will turn into nulls.
    """
    share = numeric / non_null
    if share < 0.5:
        return {}
    column = ident(name)
    codes = con.execute(
        f"SELECT DISTINCT {column} FROM t WHERE {column} IS NOT NULL "
        f"AND TRY_CAST({column} AS DOUBLE) IS NULL ORDER BY 1 LIMIT 5"
    ).fetchall()
    return {
        "numeric_text_share": round(share, 4),
        "non_numeric_values": [str(code[0]) for code in codes],
    }


def _describe_numeric(con: duckdb.DuckDBPyConnection, name: str, exact: bool) -> dict[str, Any]:
    """The same fields as pandas ``describe()``."""
    column = f"CAST({ident(name)} AS DOUBLE)"
    quantile = "quantile_cont" if exact else "approx_quantile"
    row = con.execute(
        f"SELECT count({column}), avg({column}), stddev_samp({column}), min({column}), "
        f"{quantile}({column}, 0.25), {quantile}({column}, 0.5), {quantile}({column}, 0.75), "
        f"max({column}) FROM t"
    ).fetchall()[0]
    keys = ["count", "mean", "std", "min", "25%", "50%", "75%", "max"]
    return {
        key: None if value is None else float(value) for key, value in zip(keys, row, strict=True)
    }


def _records_json(frame: pd.DataFrame) -> Any:
    with np.errstate(invalid="ignore"):
        raw = frame.to_json(orient="records", date_format="iso", default_handler=str)
    return json.loads(raw)


def _finite(value: Any) -> Any:
    """Replace NaN and infinities, which JSONB rejects, with null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_finite(item) for item in value]
    return value


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sql_literal(path: Path) -> str:
    return "'" + path.resolve().as_posix().replace("'", "''") + "'"
