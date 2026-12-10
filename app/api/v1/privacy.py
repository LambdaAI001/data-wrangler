"""What Bella masks before text reaches the language model, and how much it has masked."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import (
    ConversationServiceDep,
    ConversationUser,
    CurrentWorkspace,
    DbSession,
    Require,
    SettingsDep,
)
from app.auth.permissions import Permission
from app.privacy.entities import MASKED_ENTITIES, NOT_MASKED
from app.schemas.privacy import MaskedEntityRead, PrivacyPolicy, PrivacyStats, RevealedValues
from app.services.privacy_reveal import reveal_values
from app.services.privacy_stats import privacy_stats
from app.services.workspaces import WorkspaceContext

router = APIRouter(prefix="/privacy", tags=["privacy"])

UsageReader = Annotated[WorkspaceContext, Depends(Require(Permission.USAGE_READ))]


@router.get("", response_model=PrivacyPolicy)
async def get_privacy_policy(_: CurrentWorkspace, settings: SettingsDep) -> PrivacyPolicy:
    """The personal data types masked before anything is sent to the AI model."""
    return PrivacyPolicy(
        enabled=settings.privacy_enabled,
        engine="Presidio",
        masked=[
            MaskedEntityRead(type=e.type, label=e.label, example=e.example) for e in MASKED_ENTITIES
        ],
        not_masked=list(NOT_MASKED),
        min_group_size_default=settings.privacy_min_group_size,
    )


@router.get("/stats", response_model=PrivacyStats)
async def get_privacy_stats(
    workspace: UsageReader,
    session: DbSession,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> PrivacyStats:
    """Answers protected and values masked in this workspace (counts only)."""
    return await privacy_stats(session, workspace.id, days)


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/reveal",
    response_model=RevealedValues,
)
async def reveal_masked_values(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    workspace: ConversationUser,
    service: ConversationServiceDep,
) -> RevealedValues:
    """The personal data masked in one answer, in full. Each reveal is audited."""
    return await reveal_values(service, workspace, conversation_id, message_id)
