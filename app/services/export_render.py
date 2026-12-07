"""Rendering an export report: self-contained HTML, or a Word document.

Answers are model-written markdown: raw HTML in them is escaped, never rendered, and
unsafe link schemes are dropped. Code and its output go in an appendix, so a reader can
check every figure.
"""

import base64
import html
import io
from dataclasses import dataclass, field
from datetime import datetime

from docx import Document
from docx.document import Document as DocxDocument
from docx.shared import Inches, Pt
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.services.export_math import PLACEHOLDER, Formula, extract_math, mathml_html
from app.services.export_omml import omml

_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
_CHART_PLACEHOLDER = "This interactive chart could not be included in the export."


@dataclass(frozen=True, slots=True)
class CodeStep:
    code: str
    output: str
    is_error: bool


@dataclass(slots=True)
class ReportTurn:
    question: str
    answer: str
    error: str | None
    model: str | None
    asked_at: datetime
    charts: list[tuple[str, bytes | None]] = field(default_factory=list)
    """(filename, PNG); the PNG is None for a chart that could not be rendered."""
    steps: list[CodeStep] = field(default_factory=list)
    used_data: bool = True
    """False when the answer touched no tool at all ("thanks", a reworded answer)."""

    @property
    def verified(self) -> bool:
        return any(not step.is_error for step in self.steps)

    @property
    def status(self) -> str:
        if self.verified:
            return "verified by code"
        return "not verified" if self.used_data else "no data used"


@dataclass(frozen=True, slots=True)
class Report:
    title: str
    created_at: datetime
    datasets: list[str]
    turns: list[ReportTurn]


_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:52rem;
margin:2rem auto;padding:0 1rem;color:#1f2328;line-height:1.55}
h1{font-size:1.6rem;margin-bottom:.2rem} .meta{color:#59636e;font-size:.9rem}
section.turn{border-top:1px solid #d1d9e0;padding-top:1rem;margin-top:1.5rem}
.question{font-weight:600;font-size:1.05rem} .error{color:#cf222e}
.badge{display:inline-block;font-size:.75rem;padding:.1rem .45rem;border-radius:1rem;
background:#dafbe1;color:#116329;margin-left:.4rem} .badge.no{background:#fff1e5;color:#953800}
.badge.plain{background:#eef0f3;color:#57606a}
table{border-collapse:collapse;margin:.6rem 0} th,td{border:1px solid #d1d9e0;padding:.3rem .6rem}
img{max-width:100%;border:1px solid #d1d9e0;border-radius:4px;margin:.5rem 0}
pre{background:#f6f8fa;padding:.75rem;overflow:auto;border-radius:4px;font-size:.85rem}
details{margin:.5rem 0} summary{cursor:pointer;color:#59636e}
math{font-size:1.05em} math[display=block]{display:block;margin:.6rem 0;overflow-x:auto}
""".strip()


def _answer_html(markdown: str) -> str:
    """The answer as HTML, with formulas as native MathML (browsers render it directly)."""
    text, formulas = extract_math(markdown)
    rendered = _MARKDOWN.render(text)
    return PLACEHOLDER.sub(lambda m: mathml_html(formulas[int(m[1])]), rendered)


def render_html(report: Report) -> str:
    esc = html.escape
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>{esc(report.title)}</title><style>{_CSS}</style></head><body>",
        f"<h1>{esc(report.title)}</h1>",
        f"<p class='meta'>Exported from Bella. Conversation started "
        f"{report.created_at:%Y-%m-%d %H:%M} UTC."
        + (f" Datasets: {esc(', '.join(report.datasets))}." if report.datasets else "")
        + "</p>",
    ]
    for number, turn in enumerate(report.turns, start=1):
        tone = "" if turn.verified else " no" if turn.used_data else " plain"
        badge = f"<span class='badge{tone}'>{turn.status}</span>"
        parts.append(
            f"<section class='turn'><p class='question'>{number}. {esc(turn.question)}</p>"
        )
        if turn.error:
            parts.append(f"<p class='error'>{esc(turn.error)}</p>")
        else:
            parts.append(f"<div class='answer'>{_answer_html(turn.answer)}</div>")
            parts.append(f"<p class='meta'>{esc(turn.model or '')}{badge}</p>")
        for filename, png in turn.charts:
            if png is None:
                parts.append(f"<p class='meta chart-missing'>{esc(_CHART_PLACEHOLDER)}</p>")
                continue
            encoded = base64.b64encode(png).decode()
            parts.append(f"<img alt='{esc(filename)}' src='data:image/png;base64,{encoded}'>")
        if turn.steps:
            parts.append("<details><summary>How this was computed</summary>")
            for step in turn.steps:
                label = "Code (failed, then retried)" if step.is_error else "Code"
                parts.append(f"<p class='meta'>{label}</p><pre>{esc(step.code)}</pre>")
                if step.output:
                    parts.append(f"<p class='meta'>Output</p><pre>{esc(step.output)}</pre>")
            parts.append("</details>")
        parts.append("</section>")
    parts.append("</body></html>")
    return "".join(parts)


# --- Word -------------------------------------------------------------------------------


def render_docx(report: Report) -> bytes:
    document = Document()
    document.add_heading(report.title, level=0)
    meta = f"Exported from Bella. Conversation started {report.created_at:%Y-%m-%d %H:%M} UTC."
    if report.datasets:
        meta += f" Datasets: {', '.join(report.datasets)}."
    document.add_paragraph(meta).runs[0].italic = True

    for number, turn in enumerate(report.turns, start=1):
        document.add_heading(f"{number}. {turn.question}", level=2)
        if turn.error:
            document.add_paragraph(turn.error)
        else:
            _markdown_to_docx(document, turn.answer)
            note = document.add_paragraph(f"{turn.model or ''} · {turn.status}")
            note.runs[0].italic = True
        for _, png in turn.charts:
            if png is None:
                document.add_paragraph(_CHART_PLACEHOLDER).runs[0].italic = True
                continue
            document.add_picture(io.BytesIO(png), width=Inches(6))

    with_code = [(n, t) for n, t in enumerate(report.turns, start=1) if t.steps]
    if with_code:
        document.add_page_break()  # type: ignore[no-untyped-call]
        document.add_heading("Appendix: how each answer was computed", level=1)
        for number, turn in with_code:
            document.add_heading(f"Answer {number}", level=3)
            for step in turn.steps:
                document.add_paragraph("Code (failed, then retried)" if step.is_error else "Code")
                _monospace(document, step.code)
                if step.output:
                    document.add_paragraph("Output")
                    _monospace(document, step.output)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _monospace(document: DocxDocument, text: str) -> None:
    paragraph = document.add_paragraph()
    run = paragraph.add_run(text)
    run.font.name = "Consolas"
    run.font.size = Pt(9)


def _markdown_to_docx(document: DocxDocument, markdown: str) -> None:
    """The common subset of markdown answers use: headings, paragraphs with bold, italic
    and code, bullet and numbered lists, tables and code blocks."""
    text, formulas = extract_math(markdown)
    tokens = _MARKDOWN.parse(text)
    lists: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.type in ("bullet_list_open", "ordered_list_open"):
            lists.append("List Bullet" if token.type == "bullet_list_open" else "List Number")
        elif token.type in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif token.type == "heading_open":
            level = min(int(token.tag[1]) + 2, 9)
            _add_inline(document.add_heading("", level=level), tokens[index + 1], formulas)
            index += 2
        elif token.type == "paragraph_open":
            style = lists[-1] if lists else None
            paragraph = document.add_paragraph(style=style)
            _add_inline(paragraph, tokens[index + 1], formulas)
            index += 2
        elif token.type in ("fence", "code_block"):
            _monospace(document, token.content.rstrip())
        elif token.type == "table_open":
            index = _add_table(document, tokens, index, formulas)
        index += 1


def _add_text(paragraph: Paragraph, text: str, formulas: list[Formula]) -> list[Run]:
    """Text with formula placeholders: runs for the text, Word equations for the math."""
    runs: list[Run] = []
    alone = PLACEHOLDER.fullmatch(text.strip()) is not None
    position = 0
    for match in PLACEHOLDER.finditer(text):
        if match.start() > position:
            runs.append(paragraph.add_run(text[position : match.start()]))
        formula = formulas[int(match[1])]
        equation = omml(formula.latex, formula.display and alone)
        if equation is None:
            runs.append(paragraph.add_run(formula.latex))
        else:
            paragraph._p.append(equation)
        position = match.end()
    if position < len(text):
        runs.append(paragraph.add_run(text[position:]))
    return runs


def _add_inline(paragraph: Paragraph, inline: Token, formulas: list[Formula]) -> None:
    bold = italic = False
    for child in inline.children or []:
        if child.type == "strong_open":
            bold = True
        elif child.type == "strong_close":
            bold = False
        elif child.type == "em_open":
            italic = True
        elif child.type == "em_close":
            italic = False
        elif child.type == "code_inline":
            run = paragraph.add_run(child.content)
            run.bold, run.italic = bold, italic
            run.font.name = "Consolas"
        elif child.type in ("text", "softbreak"):
            text = " " if child.type == "softbreak" else child.content
            for run in _add_text(paragraph, text, formulas):
                run.bold, run.italic = bold, italic


def _add_table(
    document: DocxDocument, tokens: list[Token], start: int, formulas: list[Formula]
) -> int:
    rows: list[list[Token]] = []
    index = start
    while tokens[index].type != "table_close":
        token = tokens[index]
        if token.type == "tr_open":
            rows.append([])
        elif token.type == "inline" and rows:
            rows[-1].append(token)
        index += 1
    if rows:
        width = max(len(r) for r in rows)
        table = document.add_table(rows=len(rows), cols=width)
        table.style = "Table Grid"
        for r, row in enumerate(rows):
            for c, inline in enumerate(row):
                paragraph = table.cell(r, c).paragraphs[0]
                _add_inline(paragraph, inline, formulas)
                if r == 0:
                    for run in paragraph.runs:
                        run.bold = True
    return index
