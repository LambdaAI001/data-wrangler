"""Exporting a conversation as a report: self-contained HTML or a Word document.

Each answer is shown with its charts and, in an appendix, the code that produced its
numbers and that code's output, so a reader can check every figure ("no number without
code" carries over to the report). Answers are model-written markdown: raw HTML in them
is escaped, never rendered, and unsafe link schemes are dropped.

Interactive (Vega-Lite) charts are rendered to PNG here with vl-convert, offline: specs
that reference anything external are refused, and the renderer may load nothing. A chart
that cannot be rendered becomes a short placeholder; it never fails the export.
"""

import re
import uuid
from dataclasses import dataclass
from typing import Any

import anyio
import structlog

from app.auth.context import WorkspaceContext
from app.db.models import Artifact, MessageRole
from app.executor.artifacts import PNG, check_renderable, is_vegalite, parse_spec
from app.infra.storage import ObjectStore
from app.repositories.datasets import DatasetRepository
from app.services.audit import AuditLog
from app.services.conversations import ConversationService
from app.services.export_render import CodeStep, Report, ReportTurn, render_docx, render_html

logger = structlog.get_logger(__name__)

_OUTPUT_CHARS = 2_000
_CHART_MAX_ROWS = 5_000
_CHART_RENDER_TIMEOUT_S = 30.0
# Rendering is CPU-heavy; a couple at a time keeps exports from starving the API.
_RENDER_LIMITER = anyio.CapacityLimiter(2)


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
            turn.used_data = bool(message.tool_calls)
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


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
