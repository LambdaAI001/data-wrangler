"""Storing and serving files the agent produces."""

import mimetypes
import uuid
from collections.abc import AsyncIterator

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import NotFoundError
from app.db.models import Artifact
from app.executor import ArtifactFile
from app.executor.artifacts import is_vegalite
from app.infra.storage import ObjectStore
from app.repositories.artifacts import ArtifactRepository
from app.services.conversations import can_see_conversation
from app.services.workspaces import WorkspaceContext

logger = structlog.get_logger(__name__)


class ArtifactService:
    """Records artifacts in their own short transactions.

    Artifacts are saved while the agent is still running, so a client can fetch a chart as
    soon as its event arrives, before the answer (and its message row) exists.
    """

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], storage: ObjectStore
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage

    async def record(
        self, workspace_id: uuid.UUID, conversation_id: uuid.UUID, file: ArtifactFile
    ) -> Artifact:
        artifact_id = uuid.uuid4()
        extension = (
            ".vl.json"
            if is_vegalite(file.content_type)
            else mimetypes.guess_extension(file.content_type) or ""
        )
        prefix = f"workspaces/{workspace_id}/conversations/{conversation_id}/artifacts"
        key = f"{prefix}/{artifact_id}{extension}"
        await self._storage.upload_bytes(key, file.data, file.content_type)
        artifact = Artifact(
            id=artifact_id,
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            filename=file.filename,
            content_type=file.content_type,
            size_bytes=len(file.data),
            storage_key=key,
        )
        try:
            async with self._session_factory() as session:
                ArtifactRepository(session).add(artifact)
                await session.commit()
        except BaseException:
            await self._storage.delete(key)
            raise
        return artifact

    async def open(
        self, workspace: WorkspaceContext, artifact_id: uuid.UUID
    ) -> tuple[Artifact, AsyncIterator[bytes]]:
        """Return the artifact and a stream of its bytes."""
        async with self._session_factory() as session:
            found = await ArtifactRepository(session).get_with_owner(workspace.id, artifact_id)
        # Charts belong to conversations, so they share the conversation's visibility.
        if found is None or not can_see_conversation(workspace, found[1]):
            raise NotFoundError("Artifact not found.")
        artifact = found[0]
        return artifact, self._storage.stream(artifact.storage_key)
