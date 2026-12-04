"""The workspace glossary and dataset column descriptions.

Anyone in the workspace can read them; members, admins and owners change them (the same
people who can change datasets). Every change is audited, without the definition text.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.glossary import GlossaryEntry
from app.auth.context import WorkspaceContext
from app.auth.permissions import Permission
from app.core.config import Settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.db.models import Dataset, GlossaryTerm
from app.services.audit import AuditLog


def clean_synonyms(term: str, synonyms: Sequence[str]) -> list[str]:
    """Trimmed, de-duplicated (ignoring case) synonyms, without the term itself."""
    seen = {term.strip().lower()}
    out = []
    for synonym in synonyms:
        value = " ".join(synonym.split())
        if value and value.lower() not in seen:
            seen.add(value.lower())
            out.append(value)
    return out


async def glossary_entries(session: AsyncSession, workspace_id: uuid.UUID) -> list[GlossaryEntry]:
    """The workspace's glossary as the agent receives it."""
    rows = await session.execute(
        select(GlossaryTerm.term, GlossaryTerm.definition, GlossaryTerm.synonyms)
        .where(GlossaryTerm.workspace_id == workspace_id)
        .order_by(func.lower(GlossaryTerm.term))
    )
    return [
        GlossaryEntry(term, definition, list(synonyms or [])) for term, definition, synonyms in rows
    ]


class GlossaryService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._audit = AuditLog(session)

    async def list(self, context: WorkspaceContext) -> Sequence[GlossaryTerm]:
        context.require(Permission.DATASETS_READ)
        statement = (
            select(GlossaryTerm)
            .where(GlossaryTerm.workspace_id == context.id)
            .order_by(func.lower(GlossaryTerm.term))
        )
        return (await self._session.execute(statement)).scalars().all()

    async def get(self, context: WorkspaceContext, term_id: uuid.UUID) -> GlossaryTerm:
        context.require(Permission.DATASETS_READ)
        term = (
            await self._session.execute(
                select(GlossaryTerm).where(
                    GlossaryTerm.workspace_id == context.id, GlossaryTerm.id == term_id
                )
            )
        ).scalar_one_or_none()
        if term is None:
            raise NotFoundError("Glossary term not found.")
        return term

    async def create(
        self, context: WorkspaceContext, term: str, definition: str, synonyms: Sequence[str]
    ) -> GlossaryTerm:
        context.require(Permission.DATASETS_WRITE)
        count = await self._session.scalar(
            select(func.count()).where(GlossaryTerm.workspace_id == context.id)
        )
        if (count or 0) >= self._settings.glossary_max_terms:
            raise BadRequestError(
                f"The glossary is full ({self._settings.glossary_max_terms} terms). "
                "Remove terms you no longer use first."
            )
        name = " ".join(term.split())
        entry = GlossaryTerm(
            id=uuid.uuid4(),  # known before the insert, which waits for the guarded commit
            workspace_id=context.id,
            term=name,
            definition=definition.strip(),
            synonyms=clean_synonyms(name, synonyms),
            created_by=context.user_id,
            updated_by=context.user_id,
        )
        self._session.add(entry)
        self._audit.record_for(
            context, "glossary.term_created", "glossary_term", entry.id, {"term": name}
        )
        await self._commit_unique()
        await self._session.refresh(entry)
        return entry

    async def update(
        self, context: WorkspaceContext, term_id: uuid.UUID, changes: dict[str, Any]
    ) -> GlossaryTerm:
        """Apply ``changes`` (only the fields sent)."""
        context.require(Permission.DATASETS_WRITE)
        entry = await self.get(context, term_id)
        if "term" in changes:
            entry.term = " ".join(str(changes["term"]).split())
        if "definition" in changes:
            entry.definition = str(changes["definition"]).strip()
        if "synonyms" in changes or "term" in changes:
            entry.synonyms = clean_synonyms(entry.term, changes.get("synonyms", entry.synonyms))
        entry.updated_by = context.user_id
        self._audit.record_for(
            context,
            "glossary.term_updated",
            "glossary_term",
            entry.id,
            {"term": entry.term, "fields": sorted(changes)},
        )
        await self._commit_unique()
        await self._session.refresh(entry)
        return entry

    async def delete(self, context: WorkspaceContext, term_id: uuid.UUID) -> None:
        context.require(Permission.DATASETS_WRITE)
        entry = await self.get(context, term_id)
        self._audit.record_for(
            context, "glossary.term_deleted", "glossary_term", entry.id, {"term": entry.term}
        )
        await self._session.delete(entry)
        await self._session.commit()

    async def set_column_notes(
        self, context: WorkspaceContext, dataset: Dataset, notes: dict[str, str]
    ) -> Dataset:
        """Replace a dataset's column descriptions. Blank descriptions are dropped; every
        column named must exist in the dataset."""
        context.require(Permission.DATASETS_WRITE)
        columns = {
            str(c.get("name"))
            for c in (dataset.profile or {}).get("columns") or []
            if isinstance(c, dict)
        }
        unknown = sorted(name for name in notes if name not in columns)
        if unknown:
            raise BadRequestError(
                "These columns are not in the dataset.", details={"columns": unknown[:20]}
            )
        cleaned = {name: text.strip() for name, text in notes.items() if text.strip()}
        dataset.column_notes = cleaned or None
        self._audit.record_for(
            context,
            "dataset.column_notes_updated",
            "dataset",
            dataset.id,
            {"columns": sorted(cleaned)},
        )
        await self._session.commit()
        await self._session.refresh(dataset)
        return dataset

    async def _commit_unique(self) -> None:
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("That term is already in the glossary.") from exc
