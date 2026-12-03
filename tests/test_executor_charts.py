"""show_chart: interactive Vega-Lite charts from agent code, with their safety caps."""

import json
import re

import pytest

from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from tests.executor_support import LIMITS

pytestmark = pytest.mark.anyio


@pytest.fixture
def executor() -> SubprocessExecutor:
    return SubprocessExecutor(LIMITS)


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


async def test_period_columns_are_charted_as_timestamps(executor: SubprocessExecutor) -> None:
    code = (
        "df = pd.DataFrame({'date': pd.to_datetime(['2024-01-15', '2024-02-15']), 'v': [1, 2]})\n"
        "df['month'] = df['date'].dt.to_period('M')\n"
        "show_chart(alt.Chart(df[['month', 'v']]).mark_line().encode(x='month:T', y='v:Q'))"
    )

    result = await executor.execute(code, {}, timeout_s=60)

    assert result.ok, result.error
    assert len(result.artifacts) == 1


async def test_unserializable_chart_data_gets_an_actionable_error(
    executor: SubprocessExecutor,
) -> None:
    code = (
        "df = pd.DataFrame({'k': ['a', 'b'], 'v': [object(), object()]})\n"
        "show_chart(alt.Chart(df).mark_bar().encode(x='k:N', y='v:N'))"
    )

    result = await executor.execute(code, {}, timeout_s=60)

    assert not result.ok
    assert "astype(str)" in (result.error or "")
