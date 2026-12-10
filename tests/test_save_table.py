"""save_table: the runner writes tables, the executors hand them over, checked for shape."""

import base64
import io
from pathlib import Path

import httpx
import pandas as pd
import pytest
from pydantic import SecretStr

from app.executor import artifacts, runner
from app.executor.sandbox import SandboxExecutor
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.sandbox.server import SandboxSettings, create_app
from tests.executor_support import LIMITS

pytestmark = pytest.mark.anyio

TOKEN = "test-sandbox-token"


def _frame(data: bytes) -> pd.DataFrame:
    return pd.read_parquet(io.BytesIO(data))


@pytest.fixture
def executor() -> SubprocessExecutor:
    return SubprocessExecutor(LIMITS)


@pytest.fixture
def claims(tmp_path: Path) -> Path:
    path = tmp_path / "claims.parquet"
    pd.DataFrame(
        {"region": ["Nairobi", "Mombasa", "Nairobi"], "amount": ["100", "..", "250"]}
    ).to_parquet(path)
    return path


def test_the_runner_names_tables_as_the_api_checks_them() -> None:
    # runner.py imports nothing from app, so it keeps its own copy of the rules.
    assert runner.TABLE_NAME.pattern == artifacts.TABLE_NAME.pattern
    assert runner.TABLE_DESCRIPTION_CHARS == artifacts.TABLE_DESCRIPTION_CHARS


def test_tables_are_written_as_plain_columns(tmp_path: Path) -> None:
    recorder = runner.TableRecorder(tmp_path, max_tables=3, max_bytes=1_000_000)
    by_region = (
        pd.DataFrame({"region": ["a", "b", "a"], "amount": [1, 2, 3]})
        .groupby("region")[["amount"]]
        .agg(["sum", "count"])
    )

    recorder.save_table(by_region, "Totals by Region!", "  claim totals\n per region ")

    assert recorder.saved == {"totals_by_region": "claim totals per region"}
    saved = pd.read_parquet(tmp_path / "table_totals_by_region.parquet")
    # The groupby keys became a column; nested labels were joined.
    assert list(saved.columns) == ["region", "amount_sum", "amount_count"]
    assert saved["amount_sum"].tolist() == [4, 2]


def test_periods_are_saved_as_timestamps(tmp_path: Path) -> None:
    recorder = runner.TableRecorder(tmp_path, max_tables=1, max_bytes=1_000_000)
    months = pd.DataFrame({"month": pd.period_range("2026-01", periods=2, freq="M")})

    recorder.save_table(months, "months")

    saved = pd.read_parquet(tmp_path / "table_months.parquet")
    assert pd.api.types.is_datetime64_any_dtype(saved["month"])


@pytest.mark.parametrize(
    ("table", "name", "message"),
    [
        ([1, 2], "t", "takes a pandas DataFrame"),
        (pd.DataFrame({"a": [1]}), "1st", "starting with a letter"),
        (pd.DataFrame({"a": [1]}), "!!!", "starting with a letter"),
        (pd.DataFrame([[1, 2]], columns=["a", "a"]), "t", "unique"),
        (pd.DataFrame(index=pd.RangeIndex(2)), "t", "no columns"),
        (pd.DataFrame({"mixed": [1, "x", 2.5]}), "t", "one type"),
    ],
)
def test_unsavable_tables_are_explained(
    tmp_path: Path, table: object, name: str, message: str
) -> None:
    recorder = runner.TableRecorder(tmp_path, max_tables=3, max_bytes=1_000_000)

    with pytest.raises((TypeError, ValueError), match=message):
        recorder.save_table(table, name)

    assert recorder.saved == {}
    assert list(tmp_path.iterdir()) == []


def test_tables_are_capped_in_size_and_number(tmp_path: Path) -> None:
    recorder = runner.TableRecorder(tmp_path, max_tables=1, max_bytes=2_000)
    recorder.save_table(pd.DataFrame({"a": [1]}), "first")

    # Saving the same name again replaces it, within the cap.
    recorder.save_table(pd.DataFrame({"a": [2]}), "first")
    with pytest.raises(RuntimeError, match="At most 1 tables"):
        recorder.save_table(pd.DataFrame({"a": [1]}), "second")
    big = runner.TableRecorder(tmp_path / "big", max_tables=1, max_bytes=2_000)
    (tmp_path / "big").mkdir()
    with pytest.raises(ValueError, match="too large"):
        big.save_table(pd.DataFrame({"a": [str(n) * 20 for n in range(500)]}), "large")

    assert list(recorder.saved) == ["first"]
    assert pd.read_parquet(tmp_path / "table_first.parquet")["a"].tolist() == [2]
    assert list((tmp_path / "big").iterdir()) == []


async def test_a_run_hands_over_the_tables_it_saved(
    executor: SubprocessExecutor, claims: Path
) -> None:
    code = (
        "clean = df_claims.assign(amount=pd.to_numeric(df_claims['amount'], errors='coerce'))\n"
        "save_table(clean.dropna(), 'claims_clean', 'claims with numeric amounts')"
    )

    result = await executor.execute(code, {"df_claims": claims}, timeout_s=60)

    assert result.ok, result.error
    [table] = result.tables
    assert (table.name, table.description) == ("claims_clean", "claims with numeric amounts")
    assert _frame(table.data)["amount"].tolist() == [100.0, 250.0]


async def test_sessions_hand_over_each_runs_tables(
    executor: SubprocessExecutor, claims: Path
) -> None:
    async with executor.session() as session:
        first = await session.execute(
            "save_table(df_claims, 'everything')", {"df_claims": claims}, timeout_s=60
        )
        second = await session.execute("print('nothing saved')", {}, timeout_s=60)

    assert [t.name for t in first.tables] == ["everything"]
    assert second.tables == []


async def test_the_limits_reach_the_runner(claims: Path) -> None:
    executor = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=LIMITS.memory_bytes,
            max_output_chars=2_000,
            max_artifacts=0,
            max_artifact_bytes=1,
            max_tables=1,
            max_table_bytes=100,  # every Parquet file is larger
        )
    )

    result = await executor.execute("save_table(df_claims, 'x')", {"df_claims": claims}, 60)

    assert result.error is not None
    assert "too large to save" in result.error
    assert result.tables == []


def test_the_executor_checks_what_the_runner_reports(tmp_path: Path) -> None:
    # The code runs in the runner's process and could rewrite its files or its report.
    executor = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=LIMITS.memory_bytes,
            max_output_chars=2_000,
            max_artifacts=0,
            max_artifact_bytes=1,
            max_tables=3,
            max_table_bytes=5_000,
        )
    )
    pd.DataFrame({"a": [1]}).to_parquet(tmp_path / "table_good.parquet")
    (tmp_path / "table_fake.parquet").write_bytes(b"not parquet at all")
    (tmp_path / "table_huge.parquet").write_bytes(b"PAR1" + b"x" * 10_000 + b"PAR1")

    tables = executor._collect_tables(
        tmp_path,
        [
            {"name": "../escape"},
            {"name": "fake"},
            {"name": "huge"},
            {"name": "missing"},
            {"name": "good", "description": "kept"},
        ],
    )

    # Only the first max_tables entries are considered.
    assert tables == []
    [good] = executor._collect_tables(tmp_path, [{"name": "good", "description": "kept"}])
    assert (good.name, good.description) == ("good", "kept")


async def test_the_sandbox_carries_tables_end_to_end(claims: Path) -> None:
    app = create_app(SandboxSettings(token=SecretStr(TOKEN), log_json=False))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://sandbox"
    ) as http:
        sandbox = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=5_000_000
        )
        result = await sandbox.execute(
            "save_table(df_claims[['region']], 'regions', 'where claims came from')",
            {"df_claims": claims},
            timeout_s=60,
        )

    assert result.ok, result.error
    [table] = result.tables
    assert table.description == "where claims came from"
    assert _frame(table.data)["region"].tolist() == ["Nairobi", "Mombasa", "Nairobi"]


async def test_the_client_does_not_trust_sandbox_tables(tmp_path: Path) -> None:
    path = tmp_path / "t.parquet"
    pd.DataFrame({"a": [1]}).to_parquet(path)
    parquet = base64.b64encode(path.read_bytes()).decode()
    not_parquet = base64.b64encode(b"PAR1 but not really").decode()
    report = {
        "stdout": "",
        "error": None,
        "artifacts": [],
        "tables": [
            {"name": "../../etc/passwd", "description": "", "data_b64": parquet},
            {"name": "fake", "description": "", "data_b64": not_parquet},
            {"name": "garbled", "description": "", "data_b64": "!!not base64"},
            {"name": "good", "description": "x" * 1000, "data_b64": parquet},
        ],
    }

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=report))
    ) as http:
        sandbox = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=1000, max_tables=5
        )
        result = await sandbox.execute("x", {}, timeout_s=5)

    [table] = result.tables
    assert table.name == "good"
    assert len(table.description) == artifacts.TABLE_DESCRIPTION_CHARS
