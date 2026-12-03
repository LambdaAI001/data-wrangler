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
    IngestionLimits,
    PreparedTable,
    prepare_tables,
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


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    source = tmp_path / name
    source.write_bytes(data)
    out = tmp_path / "out"
    out.mkdir()
    return source


def _tables(
    tmp_path: Path, name: str, data: bytes, file_format: FileFormat, **limits: object
) -> list[PreparedTable]:
    source = _write(tmp_path, name, data)
    return prepare_tables(
        source,
        file_format,
        tmp_path / "out",
        sample_rows=3,
        limits=IngestionLimits(**limits),  # type: ignore[arg-type]
    )


def _frames(tmp_path: Path, name: str, data: bytes, file_format: FileFormat) -> list[pd.DataFrame]:
    return [pd.read_parquet(t.parquet_path) for t in _tables(tmp_path, name, data, file_format)]


def _xlsx(**sheets: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    return buffer.getvalue()


def test_csv_keeps_suppression_codes_as_text(tmp_path: Path) -> None:
    data = b"year,value,country\n2007,949278,NA\n2008,..,NZ\n2009,C,\n"

    [frame] = _frames(tmp_path, "a.csv", data, FileFormat.CSV)

    assert frame["value"].tolist() == ["949278", "..", "C"]
    # "NA" (Namibia?) is data; only the empty cell is missing.
    assert frame["country"].tolist()[:2] == ["NA", "NZ"]
    assert pd.isna(frame["country"].iloc[2])


def test_csv_code_far_past_the_type_sample_is_kept(tmp_path: Path) -> None:
    # Regression guard: a sampled type guess (numeric) must not break on a late code.
    rows = "".join(f"{n},{n}\n" for n in range(30_000))
    data = f"id,value\n{rows}30000,..\n".encode()

    [frame] = _frames(tmp_path, "late.csv", data, FileFormat.CSV)

    assert len(frame) == 30_001
    assert frame["value"].iloc[-1] == ".."


def test_csv_falls_back_to_latin1(tmp_path: Path) -> None:
    data = "city,temp\nZürich,20\n".encode("latin-1")

    [frame] = _frames(tmp_path, "l1.csv", data, FileFormat.CSV)

    assert frame["city"].iloc[0] == "Zürich"


def test_csv_strips_utf8_bom(tmp_path: Path) -> None:
    [frame] = _frames(tmp_path, "bom.csv", b"\xef\xbb\xbfa,b\n1,2\n", FileFormat.CSV)
    assert list(frame.columns) == ["a", "b"]


def test_duplicate_and_blank_excel_columns_are_made_unique(tmp_path: Path) -> None:
    frame = pd.DataFrame([[1, 2, 3]], columns=["x", "x", " "])

    [converted] = _frames(tmp_path, "d.xlsx", _xlsx(S=frame), FileFormat.XLSX)

    assert len(set(converted.columns)) == 3


def test_duplicate_and_blank_csv_columns_are_made_unique(tmp_path: Path) -> None:
    [converted] = _frames(tmp_path, "d.csv", b"x,x,\n1,2,3\n", FileFormat.CSV)

    assert len(set(converted.columns)) == 3
    assert all(name.strip() for name in converted.columns)


def test_excel_sheets_become_separate_tables_and_empty_sheets_are_skipped(
    tmp_path: Path,
) -> None:
    data = _xlsx(
        First=pd.DataFrame({"a": [1, 2]}),
        Empty=pd.DataFrame(),
        Second=pd.DataFrame({"b": ["x"]}),
    )

    tables = _tables(tmp_path, "b.xlsx", data, FileFormat.XLSX)

    assert [t.sheet_name for t in tables] == ["First", "Second"]
    assert [t.row_count for t in tables] == [2, 1]


def test_mixed_type_excel_column_is_stored_as_text(tmp_path: Path) -> None:
    data = _xlsx(S=pd.DataFrame({"v": [1, "x", 2.5, None]}))

    [frame] = _frames(tmp_path, "m.xlsx", data, FileFormat.XLSX)

    assert frame["v"].tolist()[:3] == ["1", "x", "2.5"]


@pytest.mark.parametrize(
    "data",
    [b'[{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]', b'{"a": 1, "b": "x"}\n{"a": 2, "b": "y"}\n'],
    ids=["records", "json-lines"],
)
def test_json_records_and_lines(data: bytes, tmp_path: Path) -> None:
    [frame] = _frames(tmp_path, "j.json", data, FileFormat.JSON)
    assert frame["a"].tolist() == [1, 2]


def test_parquet_round_trip(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    pd.DataFrame({"a": [1.5, 2.5]}).to_parquet(buffer)

    [frame] = _frames(tmp_path, "p.parquet", buffer.getvalue(), FileFormat.PARQUET)

    assert frame["a"].tolist() == [1.5, 2.5]


@pytest.mark.parametrize(
    ("name", "data", "file_format"),
    [
        ("x.xlsx", b"PK\x03\x04 truncated", FileFormat.XLSX),
        ("x.json", b"{broken", FileFormat.JSON),
        ("x.parquet", b"PAR1 nonsense PAR1", FileFormat.PARQUET),
    ],
)
def test_unreadable_file_raises_user_safe_error(
    name: str, data: bytes, file_format: FileFormat, tmp_path: Path
) -> None:
    with pytest.raises(IngestionError, match=f"as {file_format.value.upper()}"):
        _tables(tmp_path, name, data, file_format)


def test_header_only_csv_has_no_data(tmp_path: Path) -> None:
    with pytest.raises(IngestionError, match="no data"):
        _tables(tmp_path, "h.csv", b"a,b\n", FileFormat.CSV)


def test_workbook_that_expands_too_much_is_refused(tmp_path: Path) -> None:
    data = _xlsx(S=pd.DataFrame({"a": range(5_000)}))

    with pytest.raises(IngestionError, match="too large"):
        _tables(tmp_path, "big.xlsx", data, FileFormat.XLSX, xlsx_max_uncompressed_bytes=10_000)


# --- profiling --------------------------------------------------------------------------


def test_profile_flags_numeric_text_and_shows_codes(tmp_path: Path) -> None:
    data = b"value,label\n1,a\n2,b\n..,c\nC,d\n5,e\n"

    [table] = _tables(tmp_path, "codes.csv", data, FileFormat.CSV)

    value, label = table.profile["columns"]
    assert value["numeric_text_share"] == 0.6
    assert value["non_numeric_values"] == ["..", "C"]
    assert value["dtype"] in ("str", "object")  # what the agent sees in pandas
    assert "numeric_text_share" not in label
    assert len(table.profile["sample_rows"]) == 3


def test_profile_counts_and_numeric_summary(tmp_path: Path) -> None:
    data = b"x,y\n1,a\n2,a\n,b\n3,\n"

    [table] = _tables(tmp_path, "s.csv", data, FileFormat.CSV)

    x, y = table.profile["columns"]
    assert (x["null_count"], x["unique_count"]) == (1, 3)
    assert (y["null_count"], y["unique_count"]) == (1, 2)
    summary = table.profile["numeric_summary"]["x"]
    assert (summary["count"], summary["min"], summary["50%"], summary["max"]) == (3, 1, 2, 3)
    assert table.row_count == 4


def test_large_tables_use_approximate_statistics(tmp_path: Path) -> None:
    data = b"x\n" + b"".join(f"{n}\n".encode() for n in range(100))

    [table] = _tables(tmp_path, "a.csv", data, FileFormat.CSV, exact_statistics_max_rows=10)

    [column] = table.profile["columns"]
    assert column["unique_count_approximate"] is True
    assert 90 <= column["unique_count"] <= 110


def test_profile_is_json_safe(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    pd.DataFrame(
        {"x": [1.0, float("inf"), float("nan")], "d": pd.to_datetime(["2020-01-01"] * 3)}
    ).to_parquet(buffer)

    [table] = _tables(tmp_path, "f.parquet", buffer.getvalue(), FileFormat.PARQUET)

    text = json.dumps(table.profile, allow_nan=False)  # raises if NaN/inf slipped through
    assert "2020-01-01" in text


def test_csv_dates_become_datetime_columns(tmp_path: Path) -> None:
    data = b"date,region,sales\n2024-01-01,North,10\n2024-02-01,South,12\n"

    [table] = _tables(tmp_path, "d.csv", data, FileFormat.CSV)
    frame = pd.read_parquet(table.parquet_path)

    assert pd.api.types.is_datetime64_any_dtype(frame["date"])
    assert frame["date"].iloc[1] == pd.Timestamp("2024-02-01")
    dtypes = {c["name"]: c["dtype"] for c in table.profile["columns"]}
    assert dtypes["date"].startswith("datetime64")
    assert dtypes["region"] in {"str", "object"}
