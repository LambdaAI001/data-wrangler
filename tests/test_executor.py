"""SubprocessExecutor runs real child processes; these tests need no external services."""

import sys
from pathlib import Path

import anyio
import pandas as pd
import pytest

from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from tests.executor_support import LIMITS

pytestmark = pytest.mark.anyio


@pytest.fixture
def executor() -> SubprocessExecutor:
    return SubprocessExecutor(LIMITS)


@pytest.fixture
def balance_sheet(tmp_path: Path) -> Path:
    path = tmp_path / "balance.parquet"
    pd.DataFrame({"year": [2007, 2025], "net_worth": ["949278", ".."]}).to_parquet(path)
    return path


async def test_runs_code_against_dataset_variables(
    executor: SubprocessExecutor, balance_sheet: Path
) -> None:
    code = "values = pd.to_numeric(balance['net_worth'], errors='coerce')\nprint(values.sum())"

    result = await executor.execute(code, {"balance": balance_sheet}, timeout_s=30)

    assert result.ok, result.error
    assert result.stdout.strip() == "949278.0"


async def test_sql_queries_datasets_by_variable_name(
    executor: SubprocessExecutor, balance_sheet: Path
) -> None:
    code = (
        "result = sql('SELECT count(*) AS n, max(TRY_CAST(net_worth AS DOUBLE)) AS top "
        "FROM df_balance')\nprint(int(result['n'][0]), int(result['top'][0]))"
    )

    result = await executor.execute(code, {"df_balance": balance_sheet}, timeout_s=30)

    assert result.ok, result.error
    assert result.stdout.strip() == "2 949278"


async def test_large_datasets_are_sql_only(balance_sheet: Path) -> None:
    sql_only = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=LIMITS.memory_bytes,
            max_output_chars=2_000,
            max_artifacts=0,
            max_artifact_bytes=1,
            eager_load_max_bytes=0,  # every file counts as large
        )
    )

    via_sql = await sql_only.execute(
        "print(sql('SELECT count(*) AS n FROM df_balance')['n'][0])",
        {"df_balance": balance_sheet},
        timeout_s=30,
    )
    via_pandas = await sql_only.execute(
        "df_balance['net_worth'].sum()", {"df_balance": balance_sheet}, timeout_s=30
    )

    assert via_sql.stdout.strip() == "2"
    assert via_pandas.error is not None
    assert "too large to load into memory" in via_pandas.error
    assert "sql(" in via_pandas.error


async def test_trailing_expression_is_displayed(executor: SubprocessExecutor) -> None:
    result = await executor.execute("x = 20\nx + 1", {}, timeout_s=30)
    assert result.stdout.strip() == "21"


async def test_error_shows_only_the_users_code(executor: SubprocessExecutor) -> None:
    result = await executor.execute("a = 1\nb = a / 0", {}, timeout_s=30)

    assert result.error is not None
    assert "ZeroDivisionError" in result.error
    assert "b = a / 0" in result.error
    assert "runner.py" not in result.error


async def test_syntax_error_is_reported(executor: SubprocessExecutor) -> None:
    result = await executor.execute("print(", {}, timeout_s=30)
    assert result.error is not None
    assert "SyntaxError" in result.error


async def test_output_before_an_error_is_kept(executor: SubprocessExecutor) -> None:
    result = await executor.execute("print('step 1')\nraise ValueError('bad')", {}, timeout_s=30)
    assert result.stdout.strip() == "step 1"
    assert result.error is not None
    assert "ValueError: bad" in result.error


async def test_timeout_kills_runaway_code(executor: SubprocessExecutor) -> None:
    result = await executor.execute("while True:\n    pass", {}, timeout_s=3)

    assert result.timed_out
    assert result.error == "Execution timed out after 3 seconds."


async def test_output_is_capped(executor: SubprocessExecutor) -> None:
    result = await executor.execute("print('x' * 10_000)", {}, timeout_s=30)

    assert len(result.stdout) == LIMITS.max_output_chars
    assert result.output_truncated


async def test_charts_are_returned_as_png_artifacts(executor: SubprocessExecutor) -> None:
    code = "for n in range(3):\n    plt.figure()\n    plt.plot([1, 2], [n, n])"

    result = await executor.execute(code, {}, timeout_s=60)

    assert result.ok, result.error
    assert [a.filename for a in result.artifacts] == ["chart_1.png", "chart_2.png"]  # capped
    assert all(a.data.startswith(b"\x89PNG") for a in result.artifacts)


async def test_child_does_not_inherit_secrets(
    executor: SubprocessExecutor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BELLA_NVIDIA_API_KEY", "nvapi-secret")

    result = await executor.execute(
        "import os\nprint(os.environ.get('BELLA_NVIDIA_API_KEY'))", {}, timeout_s=30
    )

    assert result.stdout.strip() == "None"


async def test_hard_exit_is_reported(executor: SubprocessExecutor) -> None:
    result = await executor.execute("import os\nos._exit(3)", {}, timeout_s=30)

    assert result.error is not None
    assert "exit code 3" in result.error


async def test_runs_in_a_temporary_working_directory(executor: SubprocessExecutor) -> None:
    result = await executor.execute("import os\nprint(os.getcwd())", {}, timeout_s=30)

    assert "bella-exec-" in result.stdout
    assert Path(result.stdout.strip()) != Path.cwd()
    assert not await anyio.Path(result.stdout.strip()).exists()  # cleaned up afterwards


@pytest.mark.skipif(sys.platform == "win32", reason="rlimits are POSIX-only")
@pytest.mark.skipif(sys.platform == "darwin", reason="macOS refuses RLIMIT_AS (see runner.py)")
async def test_memory_limit_stops_large_allocations() -> None:
    small = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=512 * 1024 * 1024,
            max_output_chars=2_000,
            max_artifacts=1,
            max_artifact_bytes=1024,
        )
    )

    result = await small.execute("block = bytearray(2 * 1024 ** 3)", {}, timeout_s=30)

    assert result.error is not None
    assert "MemoryError" in result.error


def test_runner_is_standalone() -> None:
    # The child runs with `python -I` outside the project; it must not import app.*.
    source = (Path(__file__).parents[1] / "app" / "executor" / "runner.py").read_text()
    assert "from app" not in source
    assert "import app" not in source


async def test_a_process_left_running_does_not_hold_the_run(executor: SubprocessExecutor) -> None:
    # A child the code detaches inherits the runner's file descriptors; the run must still
    # end when the code does, not when that child exits.
    code = (
        "import subprocess\n"
        "subprocess.Popen(['sleep', '20'], start_new_session=True)\n"
        "print('done')"
    )
    with anyio.fail_after(15):
        result = await executor.execute(code, {}, timeout_s=10)

    assert result.ok, result.error
    assert result.stdout.strip() == "done"
