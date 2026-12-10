"""Checking the files agent code produces before the API accepts them.

Two kinds of chart are allowed: matplotlib PNGs, and interactive charts from
``show_chart(chart)`` (see runner.py), saved as self-contained Vega-Lite specs. The runner
checks each spec, but agent code runs in the same process and could rewrite the files, and
the sandbox is not trusted either, so the API checks again before storing one, and again
before rendering one into an export.

Tables saved with ``save_table`` are Parquet files. Here they are only checked for shape
(name, size, Parquet framing); Bella then reads each one like an upload, which is the
real check (app.services.saved_tables).
"""

import json
import re
from typing import Any

PNG = "image/png"
VEGALITE_CONTENT_TYPE = re.compile(r"^application/vnd\.vegalite\.v\d{1,2}\+json$")
TABLE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
"""What ``save_table`` names a table (the runner normalises the name it is given)."""
TABLE_DESCRIPTION_CHARS = 300
_PARQUET_MAGIC = b"PAR1"


def table_filename(name: str) -> str:
    """Where the runner writes a saved table, in the run's artifacts directory."""
    return f"table_{name}.parquet"


def is_parquet(data: bytes) -> bool:
    """Whether ``data`` is framed like a Parquet file (magic bytes at both ends)."""
    return len(data) > 2 * len(_PARQUET_MAGIC) and (
        data.startswith(_PARQUET_MAGIC) and data.endswith(_PARQUET_MAGIC)
    )


def table_description(text: object) -> str:
    """A saved table's description, on one line and capped."""
    return " ".join(str(text).split())[:TABLE_DESCRIPTION_CHARS]


def is_vegalite(content_type: str) -> bool:
    return VEGALITE_CONTENT_TYPE.match(content_type) is not None


def contains_url_key(node: Any) -> bool:
    """Whether any object anywhere in a JSON value has a ``url`` key. Specs with one could
    load external data or images, so they are rejected outright."""
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if "url" in item:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def parse_spec(data: bytes) -> dict[str, Any]:
    """The spec as a dict; raises ``ValueError`` unless it is a JSON object with no
    ``url`` key anywhere."""
    try:
        spec = json.loads(data)  # JSONDecodeError and UnicodeDecodeError are ValueErrors
    except RecursionError:
        raise ValueError("The Vega-Lite spec is nested too deeply.") from None
    if not isinstance(spec, dict):
        raise ValueError("A Vega-Lite spec must be a JSON object.")
    if contains_url_key(spec):
        raise ValueError("A Vega-Lite spec must not reference external resources.")
    return spec


def check_renderable(spec: dict[str, Any], max_rows: int) -> None:
    """Raise ``ValueError`` for a spec that would be costly to render server-side: more
    than ``max_rows`` rows of inline data, or a data generator (``sequence``), which can
    produce any number of rows from a few bytes."""
    rows = 0
    datasets = spec.get("datasets")
    if isinstance(datasets, dict):
        rows += sum(len(v) for v in datasets.values() if isinstance(v, list))
    stack: list[Any] = [spec]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            data = item.get("data")
            if isinstance(data, dict):
                if "sequence" in data:
                    raise ValueError("Data generators are not rendered.")
                if isinstance(data.get("values"), list):
                    rows += len(data["values"])
            stack.extend(v for k, v in item.items() if k != "datasets")
        elif isinstance(item, list):
            stack.extend(item)
    if rows > max_rows:
        raise ValueError(f"The chart embeds {rows} rows; the limit is {max_rows}.")


def is_acceptable(content_type: str, data: bytes) -> bool:
    """Whether ``data`` is an allowed artifact type and really is what it claims to be."""
    if content_type == PNG:
        return data.startswith(b"\x89PNG")
    if is_vegalite(content_type):
        try:
            parse_spec(data)
        except ValueError:
            return False
        return True
    return False
