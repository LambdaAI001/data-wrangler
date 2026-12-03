"""Revealing the personal data masked in an answer: full values, audited."""

import uuid

from app.auth.context import WorkspaceContext
from app.core.errors import NotFoundError
from app.db.models import MessageRole
from app.schemas.privacy import MaskedValueRead, RevealedValues
from app.services.audit import AuditLog
from app.services.conversations import ConversationService


async def reveal_values(
    service: ConversationService,
    workspace: WorkspaceContext,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
) -> RevealedValues:
    """Only for an answer in a conversation the caller can see (others look not found)."""
    view = await service.get(workspace, conversation_id)
    message = next(
        (m for m in view.messages if m.id == message_id and m.role is MessageRole.ASSISTANT),
        None,
    )
    if message is None or not message.privacy:
        raise NotFoundError("No masked values for this answer.")
    values = [
        MaskedValueRead.model_validate(item)
        for item in message.privacy.get("values") or []
        if isinstance(item, dict)
    ]
    AuditLog(service.session).record_for(
        workspace, "privacy.revealed", "message", message_id, {"values": len(values)}
    )
    await service.session.commit()
    return RevealedValues(values=values)
