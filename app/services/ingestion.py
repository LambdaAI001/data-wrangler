"""Turn an uploaded file into Parquet tables plus a profile the agent can read.

CSV, JSON and Parquet are converted with DuckDB, which streams and spills to disk, so
files far larger than memory work. Excel is read with pandas (openpyxl), after a guard
against zip bombs. Every table is then profiled from its Parquet file (see profiling.py).

Everything here is synchronous and CPU-bound; callers run it in a worker thread.

SQL here is built only from identifiers and paths escaped by ``_ident``/``sql_literal`` and
from integers, never from user-supplied SQL (hence the S608 exemption in pyproject).

Values are kept as uploaded: only empty cells become null. Codes such as ``..``, ``C`` or
``NA`` stay visible, because deciding what they mean is the agent's job, not the loader's.
"""

import enum
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from app.core.errors import BadRequestError, PayloadTooLargeError, UnsupportedMediaTypeError
from app.services.profiling import ident, profile_parquet, sql_literal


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


class IngestionError(Exception):
    """The file could not be read as a table. The message is safe to show to users."""


@dataclass(frozen=True, slots=True)
class IngestionLimits:
    xlsx_max_uncompressed_bytes: int = 512 * 1024 * 1024
    xlsx_max_entries: int = 10_000
    duckdb_memory_limit: str = "1GB"
    duckdb_threads: int = 2
    exact_statistics_max_rows: int = 5_000_000
    """Above this, distinct counts and quantiles are approximate (and marked so)."""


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


def format_of(filename: str) -> FileFormat:
    """The format of an already-validated upload, from its extension."""
    return _FORMATS[Path(filename).suffix.lower()][0]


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
    source: Path,
    file_format: FileFormat,
    output_dir: Path,
    sample_rows: int,
    limits: IngestionLimits | None = None,
) -> list[PreparedTable]:
    """Convert ``source`` to one Parquet file per table in ``output_dir`` and profile each."""
    limits = limits or IngestionLimits()
    with _connect(output_dir, limits) as con:
        if file_format is FileFormat.XLSX:
            outputs = _convert_workbook(source, output_dir, limits)
        else:
            outputs = [(None, _convert_with_duckdb(con, source, file_format, output_dir))]
        prepared = []
        for sheet_name, path in outputs:
            profile = profile_parquet(con, path, sample_rows, limits.exact_statistics_max_rows)
            prepared.append(
                PreparedTable(
                    sheet_name=sheet_name,
                    parquet_path=path,
                    row_count=profile["row_count"],
                    column_count=profile["column_count"],
                    profile=profile,
                )
            )
    return prepared


# --- conversion -------------------------------------------------------------------------


def _connect(workdir: Path, limits: IngestionLimits) -> duckdb.DuckDBPyConnection:
    spill = workdir / "duckdb-spill"
    spill.mkdir(exist_ok=True)
    return duckdb.connect(
        config={
            "memory_limit": limits.duckdb_memory_limit,
            "threads": limits.duckdb_threads,
            "temp_directory": str(spill),
            # Never download extensions at runtime.
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    )


def _convert_with_duckdb(
    con: duckdb.DuckDBPyConnection, source: Path, file_format: FileFormat, output_dir: Path
) -> Path:
    label = file_format.value.upper()
    path = sql_literal(source)
    try:
        match file_format:
            case FileFormat.CSV:
                _load_csv(con, path)
            case FileFormat.JSON:
                con.execute(f"CREATE OR REPLACE TABLE src AS SELECT * FROM read_json_auto({path})")
            case FileFormat.PARQUET:
                con.execute(f"CREATE OR REPLACE VIEW src AS SELECT * FROM read_parquet({path})")
        described = con.execute("DESCRIBE src").fetchall()
        columns = [row[0] for row in described]
        types = [str(row[1]).upper() for row in described]
        (rows,) = con.execute("SELECT count(*) FROM src").fetchall()[0]
    except IngestionError:
        raise
    except duckdb.Error as exc:
        raise IngestionError(f"Could not read the file as {label}.") from exc
    if rows == 0:
        raise IngestionError("The file contains no data.")

    selection = ", ".join(
        f"{_column_expr(old, type_)} AS {ident(new)}"
        for old, new, type_ in zip(columns, unique_names(columns), types, strict=True)
    )
    output = output_dir / "table_0.parquet"
    con.execute(
        f"COPY (SELECT {selection} FROM src) TO {sql_literal(output)} "
        "(FORMAT parquet, COMPRESSION zstd)"
    )
    return output


def _column_expr(name: str, duckdb_type: str) -> str:
    """Select a column for Parquet. DATE becomes TIMESTAMP: Parquet dates load in pandas as
    generic objects, while timestamps load as datetime64 columns that charts and date
    arithmetic understand."""
    if duckdb_type == "DATE":
        return f"CAST({ident(name)} AS TIMESTAMP)"
    return ident(name)


def _load_csv(con: duckdb.DuckDBPyConnection, path: str) -> None:
    """UTF-8 first, then Latin-1 (which decodes any bytes).

    Types are inferred from a sample; if a later row contradicts the sample (a ``..``
    deep in a numeric column) the whole file is scanned to infer them instead.
    """
    for encoding in ("utf-8", "latin-1"):
        for sample_size in (20_480, -1):
            try:
                con.execute(
                    "CREATE OR REPLACE TABLE src AS SELECT * FROM read_csv("
                    f"{path}, header = true, encoding = '{encoding}', sample_size = {sample_size})"
                )
                return
            except duckdb.ConversionException:
                continue  # the sample guessed a type wrong; rescan everything
            except duckdb.InvalidInputException as exc:
                if "unicode" in str(exc).lower():
                    break  # not UTF-8; try the next encoding
                raise
    raise IngestionError("Could not read the file as CSV.")


def _convert_workbook(
    source: Path, output_dir: Path, limits: IngestionLimits
) -> list[tuple[str | None, Path]]:
    _check_workbook_size(source, limits.xlsx_max_uncompressed_bytes, limits.xlsx_max_entries)
    try:
        sheets = pd.read_excel(
            source, sheet_name=None, engine="openpyxl", keep_default_na=False, na_values=[""]
        )
    except (ValueError, zipfile.BadZipFile, KeyError, OSError) as exc:
        raise IngestionError("Could not read the file as XLSX.") from exc
    outputs: list[tuple[str | None, Path]] = []
    for name, frame in sheets.items():
        if len(frame) == 0:
            continue
        path = output_dir / f"table_{len(outputs)}.parquet"
        _normalise(frame).to_parquet(path, index=False, engine="pyarrow")
        outputs.append((str(name), path))
    if not outputs:
        raise IngestionError("The file contains no data.")
    return outputs


def _check_workbook_size(source: Path, max_bytes: int, max_entries: int) -> None:
    """Guard against zip bombs: a small .xlsx can expand to gigabytes when opened."""
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise IngestionError("Could not read the file as XLSX.") from exc
    if len(entries) > max_entries or sum(e.file_size for e in entries) > max_bytes:
        raise IngestionError("The workbook is too large to process when uncompressed.")


def _normalise(frame: pd.DataFrame) -> pd.DataFrame:
    """Make a frame safe for Parquet: unique string column names, no mixed-type columns."""
    frame = frame.copy()
    frame.columns = pd.Index(unique_names(frame.columns))
    for column in frame.columns:
        series = frame[column]
        # Parquet needs one type per column; a column mixing numbers and text (often
        # numbers with footnote codes) is kept as text so no value is lost.
        if series.dtype == object and pd.api.types.infer_dtype(series, skipna=True).startswith(
            "mixed"
        ):
            frame[column] = series.map(lambda value: None if _is_missing(value) else str(value))
    return frame


def unique_names(columns: Any) -> list[str]:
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


# --- profiling --------------------------------------------------------------------------


def profile_file(
    path: Path, sample_rows: int, limits: IngestionLimits | None = None
) -> dict[str, Any]:
    """Profile an existing Parquet file (e.g. a database import)."""
    limits = limits or IngestionLimits()
    with _connect(path.parent, limits) as con:
        return profile_parquet(con, path, sample_rows, limits.exact_statistics_max_rows)


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))
