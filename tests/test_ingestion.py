"""Upload validation, format conversion and profiling."""

import io
import json
from pathlib import Path

import pandas as pd
import pytest

from app.core.errors import BadRequestError, PayloadTooLargeError, UnsupportedMediaTypeError
from app.services.ingestion import (
    FileFormat,
    IngestionError,
    prepare_tables,
    profile_frame,
    validate_upload,
)

MAX = 1_000


# --- validation -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content_type", "expected"),
    [
        ("data.csv", "text/csv", FileFormat.CSV),
        ("DATA.CSV", "application/vnd.ms-excel", FileFormat.CSV),
        ("data.csv", "text/csv; charset=utf-8", FileFormat.CSV),
        (
            "book.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            FileFormat.XLSX,
        ),
        ("rows.json", "application/json", FileFormat.JSON),
        ("t.parquet", "application/octet-stream", FileFormat.PARQUET),
        ("t.parquet", None, FileFormat.PARQUET),
    ],
)
def test_accepts_supported_uploads(
    filename: str, content_type: str | None, expected: FileFormat
) -> None:
    file_format, _ = validate_upload(filename, content_type, 10, MAX)
    assert file_format is expected


def test_rejects_unsupported_extension() -> None:
    with pytest.raises(UnsupportedMediaTypeError) as caught:
        validate_upload("malware.exe", "application/octet-stream", 10, MAX)
    assert ".csv" in caught.value.details["supported_extensions"]


def test_rejects_content_type_that_contradicts_extension() -> None:
    with pytest.raises(UnsupportedMediaTypeError):
        validate_upload("data.csv", "image/png", 10, MAX)


def test_rejects_empty_file() -> None:
    with pytest.raises(BadRequestError):
        validate_upload("data.csv", "text/csv", 0, MAX)


def test_rejects_file_over_limit() -> None:
    with pytest.raises(PayloadTooLargeError):
        validate_upload("data.csv", "text/csv", MAX + 1, MAX)


# --- conversion -------------------------------------------------------------------------


def _prepare(data: bytes, file_format: FileFormat, tmp_path: Path) -> list[pd.DataFrame]:
    tables = prepare_tables(io.BytesIO(data), file_format, tmp_path, sample_rows=3)
    return [pd.read_parquet(table.parquet_path) for table in tables]


def test_csv_keeps_suppression_codes_as_text(tmp_path: Path) -> None:
    data = b"year,value,country\n2007,949278,NA\n2008,..,NZ\n2009,C,\n"

    [frame] = _prepare(data, FileFormat.CSV, tmp_path)

    assert frame["value"].tolist() == ["949278", "..", "C"]
    # "NA" (Namibia?) is data; only the empty cell is missing.
    assert frame["country"].tolist()[:2] == ["NA", "NZ"]
    assert pd.isna(frame["country"].iloc[2])


def test_csv_falls_back_to_latin1(tmp_path: Path) -> None:
    data = "city,temp\nZürich,20\n".encode("latin-1")

    [frame] = _prepare(data, FileFormat.CSV, tmp_path)

    assert frame["city"].iloc[0] == "Zürich"


def test_csv_strips_utf8_bom(tmp_path: Path) -> None:
    [frame] = _prepare(b"\xef\xbb\xbfa,b\n1,2\n", FileFormat.CSV, tmp_path)
    assert list(frame.columns) == ["a", "b"]


def test_duplicate_and_blank_column_names_are_made_unique(tmp_path: Path) -> None:
    frame = pd.DataFrame([[1, 2, 3]], columns=["x", "x", " "])
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False)

    [converted] = _prepare(buffer.getvalue(), FileFormat.XLSX, tmp_path)

    assert len(set(converted.columns)) == 3


def test_excel_sheets_become_separate_tables_and_empty_sheets_are_skipped(
    tmp_path: Path,
) -> None:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"a": [1, 2]}).to_excel(writer, sheet_name="First", index=False)
        pd.DataFrame().to_excel(writer, sheet_name="Empty", index=False)
        pd.DataFrame({"b": ["x"]}).to_excel(writer, sheet_name="Second", index=False)

    tables = prepare_tables(io.BytesIO(buffer.getvalue()), FileFormat.XLSX, tmp_path, 3)

    assert [table.sheet_name for table in tables] == ["First", "Second"]
    assert [table.row_count for table in tables] == [2, 1]


def test_mixed_type_column_is_stored_as_text(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    pd.DataFrame({"v": [1, "x", 2.5, None]}).to_excel(buffer, index=False)

    [frame] = _prepare(buffer.getvalue(), FileFormat.XLSX, tmp_path)

    assert frame["v"].tolist()[:3] == ["1", "x", "2.5"]


@pytest.mark.parametrize(
    "data",
    [b'[{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]', b'{"a": 1, "b": "x"}\n{"a": 2, "b": "y"}\n'],
    ids=["records", "json-lines"],
)
def test_json_records_and_lines(data: bytes, tmp_path: Path) -> None:
    [frame] = _prepare(data, FileFormat.JSON, tmp_path)
    assert frame["a"].tolist() == [1, 2]


def test_parquet_round_trip(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    pd.DataFrame({"a": [1.5, 2.5]}).to_parquet(buffer)

    [frame] = _prepare(buffer.getvalue(), FileFormat.PARQUET, tmp_path)

    assert frame["a"].tolist() == [1.5, 2.5]


@pytest.mark.parametrize(
    ("data", "file_format"),
    [
        (b"not a zip", FileFormat.XLSX),
        (b"{broken", FileFormat.JSON),
        (b"PAR1 nonsense", FileFormat.PARQUET),
    ],
)
def test_unreadable_file_raises_user_safe_error(
    data: bytes, file_format: FileFormat, tmp_path: Path
) -> None:
    with pytest.raises(IngestionError, match=f"as {file_format.value.upper()}"):
        _prepare(data, file_format, tmp_path)


def test_workbook_that_expands_too_much_is_refused(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    pd.DataFrame({"a": range(5_000)}).to_excel(buffer, index=False)

    with pytest.raises(IngestionError, match="too large"):
        prepare_tables(
            io.BytesIO(buffer.getvalue()),
            FileFormat.XLSX,
            tmp_path,
            sample_rows=1,
            xlsx_max_uncompressed_bytes=10_000,  # far below the sheet's expanded size
        )


def test_header_only_csv_has_no_data(tmp_path: Path) -> None:
    with pytest.raises(IngestionError, match="no data"):
        _prepare(b"a,b\n", FileFormat.CSV, tmp_path)


# --- profiling --------------------------------------------------------------------------


def test_profile_flags_numeric_text_and_shows_codes() -> None:
    frame = pd.DataFrame({"value": ["1", "2", "..", "C", "5"], "label": list("abcde")})

    profile = profile_frame(frame, sample_rows=2)

    value, label = profile["columns"]
    assert value["numeric_text_share"] == 0.6
    assert set(value["non_numeric_values"]) == {"..", "C"}
    assert "numeric_text_share" not in label
    assert len(profile["sample_rows"]) == 2


def test_profile_is_json_safe() -> None:
    frame = pd.DataFrame(
        {"x": [1.0, float("inf"), float("nan")], "d": pd.to_datetime(["2020-01-01"] * 3)}
    )

    profile = profile_frame(frame, sample_rows=3)

    text = json.dumps(profile, allow_nan=False)  # raises if NaN/inf slipped through
    assert profile["columns"][0]["null_count"] == 1
    assert "2020-01-01" in text
