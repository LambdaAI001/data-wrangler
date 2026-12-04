"""Formulas in exports: the chat's rules, MathML in HTML, native equations in Word."""

import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.export_math import Formula, extract_math, mathml_html, normalize_math
from app.services.export_omml import omml
from app.services.export_render import Report, ReportTurn, render_docx, render_html

CASES = json.loads(
    (Path(__file__).parents[1] / "web/src/lib/math-cases.json").read_text(encoding="utf-8")
)

ANSWER = (
    "Smokers pay **$24,429.09** on average.\n\n"
    "Bartlett: $\\chi^2 = 161.13$, $p = 3.41 \\times 10^{-32}$.\n\n"
    "The model:\n\n\\[\ny = \\beta_0 + \\beta_1 x\n\\]\n\n"
    "| Term | Value |\n|---|---|\n| $\\hat{\\beta}_1$ | 2.58 |\n\n"
    "Sum: \\(\\sum_{i=1}^{n} x_i\\), ratio \\(\\frac{a}{b}\\). Code: `$x$`."
)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_shared_cases_match_the_chat(case: dict[str, str]) -> None:
    assert normalize_math(case["in"]) == case["out"]


def test_formulas_become_placeholders_outside_code() -> None:
    text, formulas = extract_math(ANSWER)
    assert "$24,429.09" in text
    assert "`$x$`" in text
    assert len(formulas) == 6
    assert [f.latex for f in formulas if f.display] == ["y = \\beta_0 + \\beta_1 x"]


def test_mathml_is_allowlisted() -> None:
    linked = mathml_html(Formula("\\href{javascript:alert(1)}{x}", False))
    assert "href" not in linked
    assert "javascript" not in linked
    assert mathml_html(Formula("\\frac{a}{b}", True)).startswith("<math")


def _report(answer: str) -> Report:
    turn = ReportTurn(
        question="Is the effect significant?",
        answer=answer,
        error=None,
        model="m",
        asked_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    return Report("Math", datetime(2026, 12, 4, tzinfo=UTC), [], [turn])


def test_html_export_renders_mathml_and_keeps_money() -> None:
    page = render_html(_report(ANSWER))
    assert page.count("<math") == 6
    assert 'display="block"' in page
    assert "$24,429.09" in page
    assert "\\chi" not in page  # no raw LaTeX left
    assert "<code>$x$</code>" in page


def test_word_export_uses_native_equations() -> None:
    data = render_docx(_report(ANSWER))
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    assert xml.count("<m:oMath>") + xml.count("<m:oMath ") >= 6
    assert "<m:oMathPara" in xml  # the display formula
    for element in ("m:sSup", "m:f>", "m:nary", "m:acc", "m:sSub"):
        assert element in xml, element
    assert "$24,429.09" in xml
    assert "\\chi" not in xml


def test_unconvertible_latex_falls_back_to_text() -> None:
    omml("\\frac{", False)  # malformed LaTeX never raises
    xml = zipfile.ZipFile(io.BytesIO(render_docx(_report("Odd: $\\unknowncmd{x}^2$")))).read(
        "word/document.xml"
    )
    assert b"Odd:" in xml
