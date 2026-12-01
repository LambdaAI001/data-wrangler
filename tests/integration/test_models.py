"""Schema behaviour that only a real Postgres can verify: constraints and cascades."""

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Artifact,
    Conversation,
    Dataset,
    DatasetStatus,
    Message,
    MessageRole,
    User,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
    conversation_datasets,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def _dataset(workspace: Workspace) -> Dataset:
    return Dataset(
        workspace_id=workspace.id,
        name="sales",
        original_filename="sales.csv",
        content_type="text/csv",
        size_bytes=10,
        upload_group_id=uuid.uuid4(),
        original_storage_key="k/original",
    )


async def _count(session: AsyncSession, model: type[object]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_new_dataset_defaults_to_uploaded(
    db_session: AsyncSession, workspace: Workspace
) -> None:
    dataset = _dataset(workspace)
    db_session.add(dataset)
    await db_session.flush()

    assert dataset.status is DatasetStatus.UPLOADED
    stored = await db_session.scalar(
        text("SELECT status FROM datasets WHERE id = :id"), {"id": dataset.id}
    )
    assert stored == "uploaded"


async def test_status_check_constraint_rejects_unknown_value(
    db_session: AsyncSession, workspace: Workspace
) -> None:
    dataset = _dataset(workspace)
    db_session.add(dataset)
    await db_session.flush()

    with pytest.raises(IntegrityError, match="ck_datasets_dataset_status"):
        await db_session.execute(
            text("UPDATE datasets SET status = 'deleted' WHERE id = :id"), {"id": dataset.id}
        )


async def test_message_position_is_unique_per_conversation(
    db_session: AsyncSession, workspace: Workspace
) -> None:
    conversation = Conversation(workspace_id=workspace.id)
    db_session.add(conversation)
    await db_session.flush()
    for _ in range(2):
        db_session.add(
            Message(
                workspace_id=workspace.id,
                conversation_id=conversation.id,
                position=0,
                role=MessageRole.USER,
                content="hi",
            )
        )

    with pytest.raises(IntegrityError, match="uq_messages_conversation_id_position"):
        await db_session.flush()


async def test_deleting_workspace_cascades_to_all_owned_rows(
    db_session: AsyncSession, workspace: Workspace
) -> None:
    dataset = _dataset(workspace)
    conversation = Conversation(workspace_id=workspace.id)
    db_session.add_all([dataset, conversation])
    await db_session.flush()
    message = Message(
        workspace_id=workspace.id,
        conversation_id=conversation.id,
        position=0,
        role=MessageRole.ASSISTANT,
        content="answer",
        tool_calls=[{"tool": "run_python", "arguments": {"code": "print(1)"}}],
    )
    db_session.add(message)
    await db_session.flush()
    db_session.add(
        Artifact(
            workspace_id=workspace.id,
            conversation_id=conversation.id,
            message_id=message.id,
            filename="chart.png",
            content_type="image/png",
            size_bytes=3,
            storage_key="k/chart.png",
        )
    )
    await db_session.execute(
        conversation_datasets.insert().values(
            conversation_id=conversation.id, dataset_id=dataset.id
        )
    )
    await db_session.flush()

    await db_session.delete(workspace)
    await db_session.flush()
    db_session.expunge_all()

    for model in (Dataset, Conversation, Message, Artifact):
        assert await _count(db_session, model) == 0, model.__name__
    links = await db_session.scalar(select(func.count()).select_from(conversation_datasets))
    assert links == 0


async def test_deleting_dataset_removes_conversation_scope_link_only(
    db_session: AsyncSession, workspace: Workspace
) -> None:
    dataset = _dataset(workspace)
    conversation = Conversation(workspace_id=workspace.id)
    db_session.add_all([dataset, conversation])
    await db_session.flush()
    await db_session.execute(
        conversation_datasets.insert().values(
            conversation_id=conversation.id, dataset_id=dataset.id
        )
    )

    await db_session.delete(dataset)
    await db_session.flush()

    assert await db_session.get(Conversation, conversation.id) is not None
    links = await db_session.scalar(select(func.count()).select_from(conversation_datasets))
    assert links == 0


async def test_membership_is_unique_per_user_and_workspace(
    db_session: AsyncSession, workspace: Workspace, user: User
) -> None:
    # `user` is already the owner of `workspace`.
    db_session.add(
        WorkspaceMembership(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.VIEWER)
    )
    with pytest.raises(IntegrityError, match="uq_workspace_memberships_workspace_id_user_id"):
        await db_session.flush()


async def test_deleting_a_user_keeps_their_datasets(
    db_session: AsyncSession, workspace: Workspace, user: User
) -> None:
    dataset = _dataset(workspace)
    dataset.created_by = user.id
    db_session.add(dataset)
    await db_session.flush()

    await db_session.delete(user)
    await db_session.flush()
    await db_session.refresh(dataset)

    assert dataset.created_by is None
