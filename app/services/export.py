"""Exporting a conversation as a report: self-contained HTML or a Word document.

Each answer is shown with its charts and, in an appendix, the code that produced its
numbers and that code's output, so a reader can check every figure ("no number without
code" carries over to the report). Answers are model-written markdown: raw HTML in them
is escaped, never rendered, and unsafe link schemes are dropped.

Interactive (Vega-Lite) charts are rendered to PNG here with vl-convert, offline: specs
that reference anything external are refused, and the renderer may load nothing. A chart
that cannot be rendered becomes a short placeholder; it never fails the export.
"""

import base64
import html
import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import anyio
import structlog
from docx import Document
from docx.document import Document as DocxDocument
from docx.shared import Inches, Pt
from docx.text.paragraph import Paragraph
from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.auth.context import WorkspaceContext
from app.db.models import Artifact, MessageRole
from app.executor.artifacts import PNG, check_renderable, is_vegalite, parse_spec
from app.infra.storage import ObjectStore
from app.repositories.datasets import DatasetRepository
from app.services.audit import AuditLog
from app.services.conversations import ConversationService

logger = structlog.get_logger(__name__)

_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
_OUTPUT_CHARS = 2_000
_CHART_MAX_ROWS = 5_000
_CHART_RENDER_TIMEOUT_S = 30.0
_CHART_PLACEHOLDER = "This interactive chart could not be included in the export."
# Rendering is CPU-heavy; a couple at a time keeps exports from starving the API.
_RENDER_LIMITER = anyio.CapacityLimiter(2)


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

    @property
    def verified(self) -> bool:
        return any(not step.is_error for step in self.steps)


@dataclass(frozen=True, slots=True)
class Report:
    title: str
    created_at: datetime
    datasets: list[str]
    turns: list[ReportTurn]


@dataclass(frozen=True, slots=True)
class ExportFile:
    filename: str
    content_type: str
    content: bytes


class ExportService:
    def __init__(self, conversations: ConversationService, storage: ObjectStore) -> None:
        self._conversations = conversations
        self._storage = storage

    async def export(
        self, workspace: WorkspaceContext, conversation_id: uuid.UUID, fmt: str
    ) -> ExportFile:
        report = await self.gather(workspace, conversation_id)
        name = _slug(report.title) or "conversation"
        session = self._conversations.session
        AuditLog(session).record_for(
            workspace, "conversation.exported", "conversation", conversation_id, {"format": fmt}
        )
        await session.commit()
        if fmt == "docx":
            return ExportFile(
                f"{name}.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                render_docx(report),
            )
        return ExportFile(f"{name}.html", "text/html; charset=utf-8", render_html(report).encode())

    async def gather(self, workspace: WorkspaceContext, conversation_id: uuid.UUID) -> Report:
        """The conversation as report data; same visibility rules as reading it."""
        view = await self._conversations.get(workspace, conversation_id)
        datasets = await DatasetRepository(self._conversations.session).list(
            workspace.id, limit=100, offset=0, ids=view.dataset_ids or None
        )
        artifacts = {
            a.id: a for a in await self._conversations.repository.artifacts(conversation_id)
        }
        turns: list[ReportTurn] = []
        for message in view.messages:
            if message.role is MessageRole.USER:
                turns.append(
                    ReportTurn(
                        question=message.content,
                        answer="",
                        error=None,
                        model=None,
                        asked_at=message.created_at,
                    )
                )
                continue
            if not turns:
                continue
            turn = turns[-1]
            turn.answer, turn.error, turn.model = (
                message.content,
                message.error_message,
                message.model,
            )
            for call in message.tool_calls or []:
                if call.get("tool") == "run_python":
                    turn.steps.append(
                        CodeStep(
                            code=str(call.get("arguments", {}).get("code", "")),
                            output=str(call.get("output", ""))[:_OUTPUT_CHARS],
                            is_error=bool(call.get("is_error")),
                        )
                    )
            for artifact_id in view.artifacts_by_message.get(message.id, []):
                artifact = artifacts.get(artifact_id)
                if artifact is not None and (
                    artifact.content_type == PNG or is_vegalite(artifact.content_type)
                ):
                    turn.charts.append((artifact.filename, await self._chart_png(artifact)))
        title = view.conversation.title or "Conversation"
        return Report(
            title=title,
            created_at=view.conversation.created_at,
            datasets=[d.name for d in datasets] if view.dataset_ids else [],
            turns=turns,
        )

    async def _chart_png(self, artifact: Artifact) -> bytes | None:
        data = b"".join([chunk async for chunk in self._storage.stream(artifact.storage_key)])
        if artifact.content_type == PNG:
            return data
        return await render_vegalite_png(data)


async def render_vegalite_png(data: bytes) -> bytes | None:
    """A Vega-Lite spec rendered to PNG, or None if it cannot be (logged, never raised)."""
    try:
        spec = parse_spec(data)
        check_renderable(spec, _CHART_MAX_ROWS)
        # On timeout the worker thread is abandoned (it cannot be interrupted) but the
        # export goes on with a placeholder.
        with anyio.fail_after(_CHART_RENDER_TIMEOUT_S):
            return await anyio.to_thread.run_sync(
                _vegalite_to_png, spec, abandon_on_cancel=True, limiter=_RENDER_LIMITER
            )
    except Exception as exc:  # noqa: BLE001  (a chart must never fail the export)
        logger.warning("export_chart_render_failed", error_type=type(exc).__name__)
        return None


def _vegalite_to_png(spec: dict[str, Any]) -> bytes:
    import vl_convert  # imported on first use: it starts a JavaScript runtime

    # An empty allow-list means the renderer may load nothing, not even local files.
    png: bytes = vl_convert.vegalite_to_png(spec, scale=2, allowed_base_urls=[])
    return png


# --- HTML -------------------------------------------------------------------------------

_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:52rem;
margin:2rem auto;padding:0 1rem;color:#1f2328;line-height:1.55}
h1{font-size:1.6rem;margin-bottom:.2rem} .meta{color:#59636e;font-size:.9rem}
section.turn{border-top:1px solid #d1d9e0;padding-top:1rem;margin-top:1.5rem}
.question{font-weight:600;font-size:1.05rem} .error{color:#cf222e}
.badge{display:inline-block;font-size:.75rem;padding:.1rem .45rem;border-radius:1rem;
background:#dafbe1;color:#116329;margin-left:.4rem} .badge.no{background:#fff1e5;color:#953800}
table{border-collapse:collapse;margin:.6rem 0} th,td{border:1px solid #d1d9e0;padding:.3rem .6rem}
img{max-width:100%;border:1px solid #d1d9e0;border-radius:4px;margin:.5rem 0}
pre{background:#f6f8fa;padding:.75rem;overflow:auto;border-radius:4px;font-size:.85rem}
details{margin:.5rem 0} summary{cursor:pointer;color:#59636e}
""".strip()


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
        badge = (
            "<span class='badge'>verified by code</span>"
            if turn.verified
            else "<span class='badge no'>not verified</span>"
        )
        parts.append(
            f"<section class='turn'><p class='question'>{number}. {esc(turn.question)}</p>"
        )
        if turn.error:
            parts.append(f"<p class='error'>{esc(turn.error)}</p>")
        else:
            parts.append(f"<div class='answer'>{_MARKDOWN.render(turn.answer)}</div>")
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
            status = "verified by code" if turn.verified else "not verified"
            note = document.add_paragraph(f"{turn.model or ''} · {status}")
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
    tokens = _MARKDOWN.parse(markdown)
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
            document.add_heading(_plain(tokens[index + 1]), level=level)
            index += 2
        elif token.type == "paragraph_open":
            style = lists[-1] if lists else None
            paragraph = document.add_paragraph(style=style)
            _add_inline(paragraph, tokens[index + 1])
            index += 2
        elif token.type in ("fence", "code_block"):
            _monospace(document, token.content.rstrip())
        elif token.type == "table_open":
            index = _add_table(document, tokens, index)
        index += 1


def _add_inline(paragraph: Paragraph, inline: Token) -> None:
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
        elif child.type in ("text", "code_inline", "softbreak"):
            text = " " if child.type == "softbreak" else child.content
            run = paragraph.add_run(text)
            run.bold, run.italic = bold, italic
            if child.type == "code_inline":
                run.font.name = "Consolas"


def _add_table(document: DocxDocument, tokens: list[Token], start: int) -> int:
    rows: list[list[str]] = []
    index = start
    while tokens[index].type != "table_close":
        token = tokens[index]
        if token.type == "tr_open":
            rows.append([])
        elif token.type == "inline" and rows:
            rows[-1].append(_plain(token))
        index += 1
    if rows:
        width = max(len(r) for r in rows)
        table = document.add_table(rows=len(rows), cols=width)
        table.style = "Table Grid"
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
                if r == 0:
                    for run in table.cell(r, c).paragraphs[0].runs:
                        run.bold = True
    return index


def _plain(inline: Token) -> str:
    return "".join(c.content for c in inline.children or [] if c.type in ("text", "code_inline"))


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
