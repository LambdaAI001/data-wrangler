"""Report rendering: content, embedded charts, and safety of model-written markdown."""

import io
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from docx import Document

from app.db.models import Artifact
from app.infra.storage import ObjectStore
from app.services import export
from app.services.conversations import ConversationService
from app.services.export import ExportService, render_vegalite_png
from app.services.export_render import CodeStep, Report, ReportTurn, render_docx, render_html
from tests.fakes import FakeStorage


def _png() -> bytes:
    """A real (tiny) PNG: Word embedding parses the image."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure = plt.figure(figsize=(1, 1))
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png")
    plt.close(figure)
    return buffer.getvalue()


PNG = _png()


def _report(answer: str, *, steps: list[CodeStep] | None = None) -> Report:
    turn = ReportTurn(
        question="What was net worth in 2007?",
        answer=answer,
        error=None,
        model="test-model",
        asked_at=datetime(2026, 12, 1, tzinfo=UTC),
        steps=steps if steps is not None else [CodeStep("print(949278)", "949278", False)],
    )
    return Report("Net worth", datetime(2026, 12, 1, tzinfo=UTC), ["Balance sheet"], [turn])


def test_html_report_shows_answer_code_and_verification() -> None:
    report = _report(
        "Net worth was **949,278**.\n\n| Year | Value |\n|---|---|\n| 2007 | 949,278 |"
    )

    page = render_html(report)

    assert "<strong>949,278</strong>" in page
    assert "<table>" in page
    assert "print(949278)" in page
    assert "verified by code" in page
    assert "Datasets: Balance sheet." in page


def test_model_written_html_and_scripts_are_escaped() -> None:
    hostile = (
        "<script>alert('x')</script> <img src=x onerror=alert(1)> [click](javascript:alert(1))"
    )

    page = render_html(_report(hostile))

    assert "<script>alert" not in page
    assert "&lt;script&gt;" in page
    assert "<img src=x" not in page
    assert 'href="javascript:' not in page


def test_question_and_code_are_escaped_too() -> None:
    report = _report("ok", steps=[CodeStep("print('<b>x</b>')", "<b>x</b>", False)])
    report.turns[0].question = "Is <b>this</b> bold?"

    page = render_html(report)

    assert "<b>" not in page


def test_unverified_answer_is_labelled() -> None:
    page = render_html(_report("A guess.", steps=[]))
    assert "not verified" in page


def test_reply_that_used_no_data_is_labelled_as_such() -> None:
    report = _report("Glad that helped.", steps=[])
    report.turns[0].used_data = False

    assert "no data used" in render_html(report)
    assert "not verified" not in render_html(report)
    document = Document(io.BytesIO(render_docx(report)))
    assert any("no data used" in p.text for p in document.paragraphs)


def test_charts_are_embedded_in_both_formats() -> None:
    report = _report("See chart.")
    report.turns[0].charts.append(("chart_1.png", PNG))

    assert "data:image/png;base64," in render_html(report)
    document = Document(io.BytesIO(render_docx(report)))
    assert len(document.inline_shapes) == 1


def test_docx_contains_answer_table_and_code_appendix() -> None:
    report = _report(
        "## Summary\n\nNet worth was **949,278**.\n\n- first\n- second\n\n"
        "| Year | Value |\n|---|---|\n| 2007 | 949,278 |"
    )

    document = Document(io.BytesIO(render_docx(report)))
    text = "\n".join(p.text for p in document.paragraphs)

    assert "Net worth was 949,278." in text
    assert "Appendix: how each answer was computed" in text
    assert "print(949278)" in text
    bold = [r.text for p in document.paragraphs for r in p.runs if r.bold]
    assert "949,278" in bold
    [table] = document.tables
    assert table.cell(1, 1).text == "949,278"


# --- Interactive (Vega-Lite) charts ---------------------------------------------------------

VEGALITE = "application/vnd.vegalite.v6+json"
SPEC = {
    "$schema": "https://vega.github.io/schema/vega-lite/v6.json",
    "title": "Sales by region",
    "data": {"values": [{"region": "North", "sales": 10}, {"region": "South", "sales": 32}]},
    "mark": "bar",
    "encoding": {
        "x": {"field": "region", "type": "nominal"},
        "y": {"field": "sales", "type": "quantitative"},
    },
}


def _service(storage: FakeStorage) -> ExportService:
    return ExportService(cast(ConversationService, None), cast(ObjectStore, storage))


async def _chart(content_type: str, data: bytes) -> bytes | None:
    storage = FakeStorage()
    storage.objects["k"] = data
    artifact = Artifact(
        id=uuid.uuid4(), filename="chart_1", content_type=content_type, storage_key="k"
    )
    return await _service(storage)._chart_png(artifact)


@pytest.mark.anyio
async def test_vegalite_chart_is_rendered_to_png_for_export() -> None:
    png = await _chart(VEGALITE, json.dumps(SPEC).encode())

    assert png is not None
    assert png.startswith(b"\x89PNG")
    report = _report("See chart.")
    report.turns[0].charts.append(("chart_1.vl.json", png))
    assert "data:image/png;base64," in render_html(report)
    assert len(Document(io.BytesIO(render_docx(report))).inline_shapes) == 1


@pytest.mark.anyio
async def test_png_chart_is_exported_as_is() -> None:
    assert await _chart("image/png", PNG) == PNG


@pytest.mark.anyio
@pytest.mark.parametrize(
    "data",
    [
        json.dumps({**SPEC, "data": {"url": "http://169.254.169.254/latest"}}).encode(),
        json.dumps({**SPEC, "data": {"sequence": {"start": 0, "stop": 1e9, "as": "x"}}}).encode(),
        b"{not json",
        json.dumps({"mark": {"type": "no-such-mark"}}).encode(),
    ],
    ids=["external-url", "generator", "not-json", "invalid-spec"],
)
async def test_unrenderable_chart_degrades_to_none(data: bytes) -> None:
    assert await render_vegalite_png(data) is None


@pytest.mark.anyio
async def test_renderer_failure_or_hang_degrades_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_: dict[str, Any]) -> bytes:
        raise RuntimeError("renderer crashed")

    monkeypatch.setattr(export, "_vegalite_to_png", broken)
    assert await render_vegalite_png(json.dumps(SPEC).encode()) is None

    def slow(_: dict[str, Any]) -> bytes:
        time.sleep(2)
        return PNG

    monkeypatch.setattr(export, "_vegalite_to_png", slow)
    monkeypatch.setattr(export, "_CHART_RENDER_TIMEOUT_S", 0.2)
    assert await render_vegalite_png(json.dumps(SPEC).encode()) is None


def test_unrendered_chart_shows_a_placeholder_in_both_formats() -> None:
    report = _report("See chart.")
    report.turns[0].charts.append(("chart_1.vl.json", None))

    assert "could not be included in the export" in render_html(report)
    document = Document(io.BytesIO(render_docx(report)))
    assert len(document.inline_shapes) == 0
    assert any("could not be included" in p.text for p in document.paragraphs)


@pytest.mark.anyio
async def test_spec_as_altair_emits_it_renders() -> None:
    import altair as alt
    import pandas as pd

    frame = pd.DataFrame({"year": [2020, 2021, 2022], "sales": [5.0, 8.5, 7.25]})
    chart = (
        alt.Chart(frame)
        .mark_line(point=True)
        .encode(x="year:O", y=alt.Y("sales:Q", title="Sales (USD m)"), tooltip=["year", "sales"])
        .properties(title="Sales")
    )

    png = await render_vegalite_png(json.dumps(chart.to_dict()).encode())

    assert png is not None
    assert png.startswith(b"\x89PNG")
