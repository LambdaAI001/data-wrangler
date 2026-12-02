"""SubprocessExecutor runs real child processes; these tests need no external services."""

import json
import re
import sys
from pathlib import Path

import anyio
import pandas as pd
import pytest

from app.executor.subprocess import ExecutorLimits, SubprocessExecutor

pytestmark = pytest.mark.anyio

LIMITS = ExecutorLimits(
    memory_bytes=2048 * 1024 * 1024,
    max_output_chars=2_000,
    max_artifacts=2,
    max_artifact_bytes=5 * 1024 * 1024,
)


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


# --- show_chart: interactive (Vega-Lite) charts --------------------------------------------

BAR_CHART = (
    "df = pd.DataFrame({'region': ['North', 'South'], 'sales': [10, 32]})\n"
    "show_chart(alt.Chart(df).mark_bar().encode(x='region:N', y='sales:Q', "
    "tooltip=['region', 'sales']).properties(title='Sales by region'))"
)


async def test_show_chart_saves_a_self_contained_vegalite_spec(
    executor: SubprocessExecutor,
) -> None:
    result = await executor.execute(BAR_CHART, {}, timeout_s=60)

    assert result.ok, result.error
    [chart] = result.artifacts
    assert chart.filename == "chart_1.vl.json"
    assert re.fullmatch(r"application/vnd\.vegalite\.v\d+\+json", chart.content_type)
    spec = json.loads(chart.data)
    major = spec["$schema"].rsplit("/v", 1)[1].split(".")[0]
    assert chart.content_type == f"application/vnd.vegalite.v{major}+json"
    assert spec["title"] == "Sales by region"
    [rows] = spec["datasets"].values()  # data inlined, not referenced
    assert rows == [{"region": "North", "sales": 10}, {"region": "South", "sales": 32}]
    assert "url" not in json.dumps(spec).replace('"$schema"', "")


async def test_show_chart_shares_numbering_and_cap_with_matplotlib(
    executor: SubprocessExecutor,
) -> None:
    code = BAR_CHART + "\nplt.plot([1, 2])\nplt.figure()\nplt.plot([3, 4])"

    result = await executor.execute(code, {}, timeout_s=60)

    assert result.ok, result.error
    assert [(a.filename, a.content_type.split(".")[0]) for a in result.artifacts] == [
        ("chart_1.vl.json", "application/vnd"),
        ("chart_2.png", "image/png"),
    ]  # LIMITS.max_artifacts is 2: the second figure is dropped


async def test_show_chart_beyond_the_artifact_cap_is_an_error(
    executor: SubprocessExecutor,
) -> None:
    result = await executor.execute(BAR_CHART + "\n" + BAR_CHART + "\n" + BAR_CHART, {}, 60)

    assert result.error is not None
    assert "At most 2 charts" in result.error
    assert len(result.artifacts) == 2  # the ones shown before the error are kept


@pytest.mark.parametrize(
    "chart",
    [
        "alt.Chart('https://example.com/data.csv').mark_point().encode(x='a:Q')",
        "alt.Chart(pd.DataFrame({'img': ['x.png']})).mark_image()"
        ".encode(url='img:N', x=alt.value(1))",
        "alt.Chart(pd.DataFrame({'a': [1]})).mark_point().encode(x='a:Q')"
        ".properties(usermeta={'nested': [{'url': 'file:///etc/passwd'}]})",
    ],
    ids=["url-data", "image-url-channel", "nested-url-key"],
)
async def test_show_chart_rejects_any_url(executor: SubprocessExecutor, chart: str) -> None:
    result = await executor.execute(f"show_chart({chart})", {}, timeout_s=60)

    assert result.error is not None
    assert "cannot load external data" in result.error
    assert result.artifacts == []


async def test_show_chart_row_cap_asks_the_model_to_aggregate() -> None:
    capped = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=LIMITS.memory_bytes,
            max_output_chars=2_000,
            max_artifacts=2,
            max_artifact_bytes=LIMITS.max_artifact_bytes,
            max_chart_rows=10,
        )
    )
    code = "show_chart(alt.Chart(pd.DataFrame({'a': range(11)})).mark_point().encode(x='a:Q'))"

    result = await capped.execute(code, {}, timeout_s=60)

    assert result.error is not None
    assert "more than 10 rows" in result.error
    assert "Aggregate" in result.error
    assert result.artifacts == []


async def test_show_chart_row_cap_covers_inline_values_too() -> None:
    capped = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=LIMITS.memory_bytes,
            max_output_chars=2_000,
            max_artifacts=2,
            max_artifact_bytes=LIMITS.max_artifact_bytes,
            max_chart_rows=10,
        )
    )
    code = (
        "data = alt.InlineData(values=[{'a': n} for n in range(11)])\n"
        "show_chart(alt.Chart(data).mark_point().encode(x='a:Q'))"
    )

    result = await capped.execute(code, {}, timeout_s=60)

    assert result.error is not None
    assert "more than 10 rows" in result.error


async def test_show_chart_size_cap_applies() -> None:
    small = SubprocessExecutor(
        ExecutorLimits(
            memory_bytes=LIMITS.memory_bytes,
            max_output_chars=2_000,
            max_artifacts=2,
            max_artifact_bytes=2_000,
        )
    )
    code = (
        "df = pd.DataFrame({'a': range(500), 'b': ['label'] * 500})\n"
        "show_chart(alt.Chart(df).mark_point().encode(x='a:Q', y='b:N'))"
    )

    result = await small.execute(code, {}, timeout_s=60)

    assert result.error is not None
    assert "too large" in result.error
    assert "limit is 2,000" in result.error


async def test_show_chart_takes_only_altair_charts(executor: SubprocessExecutor) -> None:
    result = await executor.execute("show_chart({'mark': 'bar'})", {}, timeout_s=60)

    assert result.error is not None
    assert "takes an Altair chart" in result.error


async def test_spec_rewritten_after_show_chart_is_rejected(executor: SubprocessExecutor) -> None:
    # The code runs in the runner's process and could tamper with the saved file.
    code = (
        BAR_CHART + "\nimport pathlib, glob\n"
        "[path] = glob.glob('artifacts/chart_1.vl.json')\n"
        'pathlib.Path(path).write_text(\'{"data": {"url": "http://evil"}}\')'
    )

    result = await executor.execute(code, {}, timeout_s=60)

    assert result.ok, result.error
    assert result.artifacts == []


async def test_altair_works_with_import_or_preloaded_alias(executor: SubprocessExecutor) -> None:
    code = "import altair\nprint(type(alt.Chart()).__name__, altair.Chart is alt.Chart)"

    result = await executor.execute(code, {}, timeout_s=60)

    assert result.ok, result.error
    assert result.stdout.strip() == "Chart True"
