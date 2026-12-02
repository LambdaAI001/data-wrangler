"""Report rendering: content, embedded charts, and safety of model-written markdown."""

import io
from datetime import UTC, datetime

from docx import Document

from app.services.export import CodeStep, Report, ReportTurn, render_docx, render_html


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
