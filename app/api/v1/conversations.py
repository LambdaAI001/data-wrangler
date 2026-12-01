"""Conversation endpoints, including the streamed agent answer."""

import contextlib
import math
import uuid
from typing import Any

import anyio
import structlog
from fastapi import APIRouter, Depends, status
from fastapi.responses import StreamingResponse

from app.api.deps import (
    BackgroundDep,
    ConversationServiceDep,
    ConversationUser,
    SettingsDep,
    TurnRunnerDep,
    limit_messages,
)
from app.api.sse import SSE_HEADERS, StreamItem, event_stream
from app.schemas.conversations import (
    ConversationCreate,
    ConversationDetail,
    ConversationRead,
    MessageCreate,
    MessageRead,
)
from app.services.conversations import ConversationView

router = APIRouter(prefix="/conversations", tags=["conversations"])

_STREAM_DESCRIPTION = """\
Saves the message and streams the agent's work as Server-Sent Events:

- `message_start` `{user_message_id, conversation_id}`
- `tool_call` `{call_id, tool, arguments}` (for run_python, `arguments.code` is the code)
- `tool_result` `{call_id, tool, output, is_error, duration_ms}` (output truncated)
- `artifact` `{call_id, artifact_id, filename, content_type, url}`
- `answer` `{message_id, content, model, verified, artifact_ids, prompt_tokens,
  completion_tokens, latency_ms}`, or `error` `{code, message, request_id}`
- `done` `{}`

The answer is generated and saved even if the client disconnects.
"""


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ConversationRead)
async def create_conversation(
    payload: ConversationCreate, workspace: ConversationUser, service: ConversationServiceDep
) -> ConversationRead:
    view = await service.create(workspace, payload.title, payload.dataset_ids)
    return _conversation(view)


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID, workspace: ConversationUser, service: ConversationServiceDep
) -> ConversationDetail:
    view = await service.get(workspace, conversation_id)
    return ConversationDetail(
        **_conversation(view).model_dump(),
        messages=[
            MessageRead.model_validate(message).model_copy(
                update={"artifact_ids": view.artifacts_by_message.get(message.id, [])}
            )
            for message in view.messages
        ],
    )


@router.post(
    "/{conversation_id}/messages",
    response_class=StreamingResponse,
    description=_STREAM_DESCRIPTION,
    responses={200: {"content": {"text/event-stream": {}}}},
    dependencies=[Depends(limit_messages)],
)
async def post_message(
    conversation_id: uuid.UUID,
    payload: MessageCreate,
    workspace: ConversationUser,
    service: ConversationServiceDep,
    runner: TurnRunnerDep,
    background: BackgroundDep,
    settings: SettingsDep,
) -> StreamingResponse:
    # Validation and saving the user's message happen before streaming starts, so those
    # failures are ordinary JSON errors with proper status codes.
    runner.ensure_available()
    turn = await service.start_turn(workspace, conversation_id, payload.content)
    request_id = structlog.contextvars.get_contextvars().get("request_id")

    sender, receiver = anyio.create_memory_object_stream[StreamItem](math.inf)

    async def send(event: str, data: dict[str, Any]) -> None:
        # If the client went away the run carries on, and its outcome is still saved.
        with contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
            await sender.send((event, data))

    async def run_turn() -> None:
        async with sender:
            await runner.run(turn, send, request_id)

    background.spawn(run_turn, name=f"turn:{turn.conversation_id}")
    first: StreamItem = (
        "message_start",
        {"user_message_id": str(turn.user_message_id), "conversation_id": str(conversation_id)},
    )
    return StreamingResponse(
        event_stream(first, receiver, settings.sse_heartbeat_s),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


def _conversation(view: ConversationView) -> ConversationRead:
    conversation = view.conversation
    return ConversationRead(
        id=conversation.id,
        title=conversation.title,
        dataset_ids=view.dataset_ids,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )
