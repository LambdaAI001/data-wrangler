"""Artifact download (charts produced by the agent)."""

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.api.deps import ArtifactServiceDep, ConversationUser

router = APIRouter(prefix="/artifacts", tags=["artifacts"])


@router.get(
    "/{artifact_id}",
    response_class=StreamingResponse,
    responses={200: {"content": {"image/png": {}}}},
)
async def get_artifact(
    artifact_id: uuid.UUID, workspace: ConversationUser, service: ArtifactServiceDep
) -> StreamingResponse:
    """Stream the file from storage after checking it belongs to the caller's workspace."""
    artifact, chunks = await service.open(workspace, artifact_id)
    # Read the first chunk before sending headers, so a storage failure is a proper error
    # response rather than a truncated 200.
    first = await anext(chunks, b"")

    async def body() -> AsyncIterator[bytes]:
        yield first
        async for chunk in chunks:
            yield chunk

    return StreamingResponse(
        body(),
        media_type=artifact.content_type,
        headers={
            "Content-Length": str(artifact.size_bytes),
            "Content-Disposition": f'inline; filename="{artifact.filename}"',
            # Artifacts never change after creation. "private": only the user's browser
            # may cache them, never a shared proxy.
            "Cache-Control": "private, max-age=31536000, immutable",
            "ETag": f'"{artifact.id}"',
        },
    )
