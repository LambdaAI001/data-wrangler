"""The workspace glossary: anyone can read it; members, admins and owners change it."""

import uuid

from fastapi import APIRouter, status

from app.api.deps import DatasetReader, DatasetWriter, GlossaryServiceDep
from app.core.errors import BadRequestError
from app.schemas.glossary import GlossaryTermCreate, GlossaryTermRead, GlossaryTermUpdate

router = APIRouter(prefix="/glossary", tags=["glossary"])


@router.get("", response_model=list[GlossaryTermRead])
async def list_terms(
    workspace: DatasetReader, service: GlossaryServiceDep
) -> list[GlossaryTermRead]:
    return [GlossaryTermRead.model_validate(t) for t in await service.list(workspace)]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=GlossaryTermRead)
async def create_term(
    payload: GlossaryTermCreate, workspace: DatasetWriter, service: GlossaryServiceDep
) -> GlossaryTermRead:
    """Define a term. Bella applies the definition when a question uses the term or a
    synonym. Terms are unique per workspace, ignoring capitalisation (409 otherwise)."""
    term = await service.create(workspace, payload.term, payload.definition, payload.synonyms)
    return GlossaryTermRead.model_validate(term)


@router.patch("/{term_id}", response_model=GlossaryTermRead)
async def update_term(
    term_id: uuid.UUID,
    payload: GlossaryTermUpdate,
    workspace: DatasetWriter,
    service: GlossaryServiceDep,
) -> GlossaryTermRead:
    changes = payload.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise BadRequestError("Fields cannot be set to null; omit them to keep them.")
    return GlossaryTermRead.model_validate(await service.update(workspace, term_id, changes))


@router.delete("/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_term(
    term_id: uuid.UUID, workspace: DatasetWriter, service: GlossaryServiceDep
) -> None:
    await service.delete(workspace, term_id)
