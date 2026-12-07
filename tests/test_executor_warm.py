"""The spare runner: started ahead of time, still one fresh process per run."""

from collections.abc import Iterator
from pathlib import Path

import anyio
import pytest

from app.executor.subprocess import SubprocessExecutor
from tests.executor_support import LIMITS

pytestmark = pytest.mark.anyio


@pytest.fixture
def executor() -> Iterator[SubprocessExecutor]:
    executor = SubprocessExecutor(LIMITS)
    yield executor
    executor.close()


async def test_every_run_gets_a_fresh_process_and_leaves_a_spare(
    executor: SubprocessExecutor,
) -> None:
    first = await executor.execute("import os\nleft_behind = 1\nprint(os.getcwd())", {}, 30)
    spare = executor._spare
    assert spare is not None
    assert spare.process.poll() is None

    second = await executor.execute(
        "import os\nprint(os.getcwd())\nprint('left_behind' in globals())", {}, 30
    )

    assert first.ok, first.error
    assert second.ok, second.error
    workdir, leaked = second.stdout.split()
    assert workdir != first.stdout.strip()
    assert Path(workdir).name == spare.workdir.name  # the spare served the run
    assert leaked == "False"
    assert not spare.workdir.exists()  # removed with the run


async def test_imports_happen_before_the_time_limit_starts(
    executor: SubprocessExecutor,
) -> None:
    await anyio.to_thread.run_sync(executor.prepare)
    spare = executor._spare
    assert spare is not None
    # Wait for the spare to finish importing (it then blocks reading its request).
    await anyio.sleep(10)

    result = await executor.execute("print(pd.__name__, alt.__name__)", {}, timeout_s=1)

    assert result.ok, result.error
    assert result.stdout.strip() == "pandas altair"


async def test_a_spare_that_died_is_replaced(executor: SubprocessExecutor) -> None:
    await anyio.to_thread.run_sync(executor.prepare)
    spare = executor._spare
    assert spare is not None
    spare.process.kill()
    spare.process.wait()

    result = await executor.execute("print(6 * 7)", {}, timeout_s=30)

    assert result.ok, result.error
    assert result.stdout.strip() == "42"
    assert not spare.workdir.exists()


async def test_close_stops_the_spare_and_removes_its_directory() -> None:
    executor = SubprocessExecutor(LIMITS)
    executor.prepare()
    spare = executor._spare
    assert spare is not None

    executor.close()

    assert spare.process.poll() is not None
    assert not spare.workdir.exists()
    assert executor._spare is None


def test_runs_start_with_matplotlibs_font_cache(executor: SubprocessExecutor) -> None:
    executor.prepare()
    spare = executor._spare
    assert spare is not None

    cached = [p.name for p in (spare.workdir / ".matplotlib").iterdir()]

    assert any(name.startswith("fontlist") for name in cached)
