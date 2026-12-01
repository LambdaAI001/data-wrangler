"""Turn an uploaded file into Parquet tables plus a profile the agent can read.

Everything here is synchronous, CPU-bound pandas work. Callers run it in a worker thread
so the event loop stays responsive.

Values are kept as uploaded: only empty cells become null. Codes such as ``..``, ``C`` or
``NA`` stay visible, because deciding what they mean is the agent's job, not the loader's.
"""

import csv
import enum
import json
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import pandas as pd
import pyarrow as pa

from app.core.errors import BadRequestError, PayloadTooLargeError, UnsupportedMediaTypeError


class FileFormat(enum.StrEnum):
    CSV = "csv"
    XLSX = "xlsx"
    JSON = "json"
    PARQUET = "parquet"


# Browsers and OSes report upload content types inconsistently (Windows sends
# application/vnd.ms-excel for .csv), so each format accepts its common variants.
_GENERIC_TYPES = frozenset({"application/octet-stream", ""})
_FORMATS: dict[str, tuple[FileFormat, frozenset[str]]] = {
    ".csv": (
        FileFormat.CSV,
        frozenset({"text/csv", "application/csv", "text/plain", "application/vnd.ms-excel"}),
    ),
    ".xlsx": (
        FileFormat.XLSX,
        frozenset(
            {
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/zip",
            }
        ),
    ),
    ".json": (FileFormat.JSON, frozenset({"application/json", "text/json", "text/plain"})),
    ".parquet": (
        FileFormat.PARQUET,
        frozenset({"application/vnd.apache.parquet", "application/x-parquet"}),
    ),
}
SUPPORTED_EXTENSIONS = tuple(_FORMATS)

# Only genuinely empty cells are missing; see the module docstring.
_NA_VALUES = [""]


class IngestionError(Exception):
    """The file could not be read as a table. The message is safe to show to users."""


@dataclass(frozen=True, slots=True)
class PreparedTable:
    """One converted table, written to ``parquet_path``."""

    sheet_name: str | None
    parquet_path: Path
    row_count: int
    column_count: int
    profile: dict[str, Any]


def validate_upload(
    filename: str, content_type: str | None, size: int, max_bytes: int
) -> tuple[FileFormat, str]:
    """Check an upload before anything is stored. Returns the format and extension."""
    extension = Path(filename).suffix.lower()
    if extension not in _FORMATS:
        raise UnsupportedMediaTypeError(
            f"Unsupported file type '{extension or filename}'.",
            details={"supported_extensions": list(SUPPORTED_EXTENSIONS)},
        )
    file_format, accepted_types = _FORMATS[extension]
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type not in accepted_types and media_type not in _GENERIC_TYPES:
        raise UnsupportedMediaTypeError(
            f"Content type '{media_type}' does not match a {extension} file."
        )
    if size == 0:
        raise BadRequestError("The uploaded file is empty.")
    if size > max_bytes:
        raise PayloadTooLargeError(
            "The uploaded file is too large.", details={"max_bytes": max_bytes}
        )
    return file_format, extension


def check_content(head: bytes, tail: bytes, file_format: FileFormat, extension: str) -> None:
    """Refuse files whose bytes do not match their extension (e.g. a binary renamed .csv).

    ``head`` is the start of the file (up to 64 KiB); ``tail`` its last 4 bytes.
    """
    match file_format:
        case FileFormat.XLSX:
            ok = head.startswith(b"PK\x03\x04")  # .xlsx is a zip archive
        case FileFormat.PARQUET:
            ok = head.startswith(b"PAR1") and tail == b"PAR1"
        case FileFormat.CSV | FileFormat.JSON:
            ok = b"\x00" not in head  # text files never contain NUL bytes
    if not ok:
        raise UnsupportedMediaTypeError(f"The file's content does not match its {extension} type.")


def prepare_tables(
    source: BinaryIO,
    file_format: FileFormat,
    output_dir: Path,
    sample_rows: int,
    *,
    xlsx_max_uncompressed_bytes: int = 512 * 1024 * 1024,
    xlsx_max_entries: int = 10_000,
) -> list[PreparedTable]:
    """Read ``source``, write each table as Parquet into ``output_dir``, and profile it."""
    if file_format is FileFormat.XLSX:
        _check_workbook_size(source, xlsx_max_uncompressed_bytes, xlsx_max_entries)
    tables = _read_tables(source, file_format)
    prepared = []
    for index, (sheet_name, frame) in enumerate(tables):
        frame = _normalise(frame)
        path = output_dir / f"table_{index}.parquet"
        frame.to_parquet(path, index=False, engine="pyarrow")
        prepared.append(
            PreparedTable(
                sheet_name=sheet_name,
                parquet_path=path,
                row_count=len(frame),
                column_count=len(frame.columns),
                profile=profile_frame(frame, sample_rows),
            )
        )
    return prepared


def _check_workbook_size(source: BinaryIO, max_bytes: int, max_entries: int) -> None:
    """Guard against zip bombs: a small .xlsx can expand to gigabytes when opened."""
    source.seek(0)
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise IngestionError("Could not read the file as XLSX.") from exc
    finally:
        source.seek(0)
    if len(entries) > max_entries or sum(e.file_size for e in entries) > max_bytes:
        raise IngestionError("The workbook is too large to process when uncompressed.")


def _read_tables(
    source: BinaryIO, file_format: FileFormat
) -> list[tuple[str | None, pd.DataFrame]]:
    label = file_format.value.upper()
    try:
        match file_format:
            case FileFormat.CSV:
                tables: list[tuple[str | None, pd.DataFrame]] = [(None, _read_csv(source))]
            case FileFormat.XLSX:
                sheets = pd.read_excel(
                    source,
                    sheet_name=None,
                    engine="openpyxl",
                    keep_default_na=False,
                    na_values=_NA_VALUES,
                )
                tables = [(str(name), frame) for name, frame in sheets.items()]
            case FileFormat.JSON:
                tables = [(None, _read_json(source))]
            case FileFormat.PARQUET:
                tables = [(None, pd.read_parquet(source, engine="pyarrow"))]
    except IngestionError:
        raise
    except (
        ValueError,
        UnicodeError,
        pd.errors.ParserError,
        pd.errors.EmptyDataError,
        zipfile.BadZipFile,
        pa.ArrowException,
        csv.Error,
    ) as exc:
        raise IngestionError(f"Could not read the file as {label}.") from exc

    non_empty = [(name, frame) for name, frame in tables if not _is_empty(frame)]
    if not non_empty:
        raise IngestionError("The file contains no data.")
    return non_empty


def _read_csv(source: BinaryIO) -> pd.DataFrame:
    # utf-8-sig also strips the byte-order mark Excel adds; Latin-1 decodes any byte
    # sequence, so it is the last resort.
    for encoding in ("utf-8-sig", "latin-1"):
        source.seek(0)
        try:
            return pd.read_csv(
                source,
                encoding=encoding,
                keep_default_na=False,
                na_values=_NA_VALUES,
                low_memory=False,
            )
        except UnicodeDecodeError:
            continue
    raise IngestionError("Could not decode the CSV file.")  # pragma: no cover


def _read_json(source: BinaryIO) -> pd.DataFrame:
    source.seek(0)
    try:
        return pd.read_json(source)
    except ValueError:
        source.seek(0)
        return pd.read_json(source, lines=True)


def _is_empty(frame: pd.DataFrame) -> bool:
    """A sheet or file with headers but no rows has nothing to analyse."""
    return len(frame) == 0


def _normalise(frame: pd.DataFrame) -> pd.DataFrame:
    """Make a frame safe for Parquet: unique string column names, no mixed-type columns."""
    frame = frame.copy()
    frame.columns = pd.Index(_unique_names(frame.columns))
    for column in frame.columns:
        series = frame[column]
        # Parquet needs one type per column; a column mixing numbers and text (often
        # numbers with footnote codes) is kept as text so no value is lost.
        if series.dtype == object and pd.api.types.infer_dtype(series, skipna=True).startswith(
            "mixed"
        ):
            frame[column] = series.map(lambda value: None if _is_missing(value) else str(value))
    return frame


def _unique_names(columns: pd.Index) -> list[str]:
    names: list[str] = []
    seen: dict[str, int] = {}
    for position, raw in enumerate(columns):
        name = str(raw).strip() or f"column_{position + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        seen.setdefault(name, 1)
        names.append(name)
    return names


def profile_frame(frame: pd.DataFrame, sample_rows: int) -> dict[str, Any]:
    """Summarise a frame for ``describe_dataset``. The result is JSON-safe (no NaN/inf)."""
    columns = []
    for name in frame.columns:
        series = frame[name]
        column: dict[str, Any] = {
            "name": str(name),
            "dtype": str(series.dtype),
            "null_count": int(series.isna().sum()),
            "unique_count": int(series.nunique(dropna=True)),
        }
        if not pd.api.types.is_numeric_dtype(series):
            column.update(_numeric_text_hint(series))
        columns.append(column)

    numeric = frame.select_dtypes(include="number")
    summary: Any = {}
    if not numeric.empty:
        with np.errstate(invalid="ignore"):  # infinities make std/quantiles NaN; that is fine
            summary = _records_json(numeric.describe())
    sample = _records_json(frame.head(sample_rows), orient="records") if sample_rows else []
    return {
        "row_count": len(frame),
        "column_count": len(frame.columns),
        "columns": columns,
        "sample_rows": sample,
        "numeric_summary": summary,
    }


def _numeric_text_hint(series: pd.Series) -> dict[str, Any]:
    """Flag text columns that are mostly numbers, and show the values that are not.

    This is how the agent learns that a column needs ``pd.to_numeric(errors="coerce")``
    and which codes (``..``, ``C``) it will turn into nulls.
    """
    values = series.dropna()
    if values.empty:
        return {}
    parsed = pd.to_numeric(values, errors="coerce")
    numeric_share = float(parsed.notna().mean())
    if numeric_share < 0.5:
        return {}
    non_numeric = values[parsed.isna()].astype(str).unique()[:5].tolist()
    return {"numeric_text_share": round(numeric_share, 4), "non_numeric_values": non_numeric}


def _records_json(frame: pd.DataFrame, orient: str = "columns") -> Any:
    raw = frame.to_json(orient=orient, date_format="iso", default_handler=str)  # type: ignore[call-overload]
    return _finite(json.loads(raw))


def _finite(value: Any) -> Any:
    """Replace NaN and infinities, which JSONB rejects, with null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_finite(item) for item in value]
    return value


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))
