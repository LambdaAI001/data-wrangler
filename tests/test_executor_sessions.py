"""SubprocessSession: one runner process serving every run of an answer."""

from collections.abc import AsyncIterator
from pathlib import Path

import pandas as pd
import pytest

from app.executor import ExecutionSession
from app.executor.subprocess import SessionClosedError, SubprocessExecutor, SubprocessSession
from tests.executor_support import LIMITS

pytestmark = pytest.mark.anyio


@pytest.fixture
def executor() -> SubprocessExecutor:
    return SubprocessExecutor(LIMITS)


@pytest.fixture
async def session(executor: SubprocessExecutor) -> AsyncIterator[ExecutionSession]:
    async with executor.session() as opened:
        yield opened


@pytest.fixture
def sales(tmp_path: Path) -> Path:
    path = tmp_path / "sales.parquet"
    pd.DataFrame({"amount": [10, 32]}).to_parquet(path)
    return path


@pytest.fixture
def regions(tmp_path: Path) -> Path:
    path = tmp_path / "regions.parquet"
    pd.DataFrame({"region": ["north", "south", "east"]}).to_parquet(path)
    return path


async def test_variables_persist_between_runs(session: ExecutionSession, sales: Path) -> None:
    first = await session.execute("total = int(df_sales.amount.sum())", {"df_sales": sales}, 30)
    second = await session.execute("print(total * 2)", {}, 30)

    assert first.ok
    assert first.stdout == ""
    assert second.ok, second.error
    assert second.stdout.strip() == "84"
    assert not second.session_restarted


async def test_datasets_load_once_and_later_ones_join(
    session: ExecutionSession, sales: Path, regions: Path
) -> None:
    await session.execute("df_sales['doubled'] = df_sales.amount * 2", {"df_sales": sales}, 30)
    result = await session.execute(
        "print(int(df_sales.doubled.sum()), len(df_regions))", {"df_regions": regions}, 30
    )

    # The change to df_sales survived: the dataset was not loaded a second time.
    assert result.ok, result.error
    assert result.stdout.strip() == "84 3"


async def test_sql_sees_datasets_added_later(
    session: ExecutionSession, sales: Path, regions: Path
) -> None:
    await session.execute("print(sql('select 1 as one').one[0])", {"df_sales": sales}, 30)
    result = await session.execute(
        "print(sql('select count(*) as n from df_regions').n[0])", {"df_regions": regions}, 30
    )

    assert result.ok, result.error
    assert result.stdout.strip() == "3"


async def test_errors_keep_the_session(session: ExecutionSession) -> None:
    await session.execute("kept = 7", {}, 30)
    failed = await session.execute("1 / 0", {}, 30)
    after = await session.execute("print(kept)", {}, 30)

    assert failed.error is not None
    assert "ZeroDivisionError" in failed.error
    assert after.stdout.strip() == "7"
    assert not after.session_restarted


async def test_timeout_restarts_the_session_with_its_datasets(
    session: ExecutionSession, sales: Path
) -> None:
    await session.execute("kept = 7", {"df_sales": sales}, 30)
    slow = await session.execute("while True: pass", {}, 2)
    after = await session.execute("print(len(df_sales), 'kept' in globals())", {}, 30)

    assert slow.timed_out
    assert slow.error is not None
    assert "variables" in slow.error  # the model is told what was lost
    assert after.ok, after.error
    assert after.session_restarted
    assert after.stdout.strip() == "2 False"


async def test_a_crash_restarts_the_session(session: ExecutionSession) -> None:
    crashed = await session.execute("import os; os._exit(3)", {}, 30)
    after = await session.execute("print('back')", {}, 30)

    assert crashed.error is not None
    assert "exit code 3" in crashed.error
    assert after.session_restarted
    assert after.stdout.strip() == "back"


async def test_code_cannot_forge_the_end_of_a_run(session: ExecutionSession) -> None:
    # The protocol channel is not the code's stdout: writing to file descriptor 1 (where
    # "done <id>" lines would go) neither ends the run early nor reaches the result.
    result = await session.execute(
        "import os, time\nos.write(1, b'done 1\\ndone 2\\n')\ntime.sleep(0.5)\nprint('end')",
        {},
        30,
    )
    after = await session.execute("print('next')", {}, 30)

    assert result.ok, result.error
    assert result.stdout.strip() == "end"
    assert after.stdout.strip() == "next"


async def test_each_run_returns_only_its_own_charts(session: ExecutionSession) -> None:
    chart = "plt.plot([1, 2])"
    first = await session.execute(chart, {}, 60)
    second = await session.execute("print('no chart')", {}, 30)

    assert first.ok, first.error
    assert [a.content_type for a in first.artifacts] == ["image/png"]
    assert second.artifacts == []


async def test_a_closed_session_refuses_to_run(executor: SubprocessExecutor) -> None:
    session = SubprocessSession(executor)
    await session.execute("print(1)", {}, 30)
    session.close()

    with pytest.raises(SessionClosedError):
        await session.execute("print(2)", {}, 30)


async def test_a_process_left_running_does_not_hold_the_session(
    session: ExecutionSession,
) -> None:
    code = (
        "import subprocess\n"
        "subprocess.Popen(['sleep', '20'], start_new_session=True)\n"
        "print('started')"
    )
    first = await session.execute(code, {}, 10)
    second = await session.execute("print('next')", {}, 10)

    assert first.ok, first.error
    assert first.stdout.strip() == "started"
    assert second.stdout.strip() == "next"
    assert not second.session_restarted
