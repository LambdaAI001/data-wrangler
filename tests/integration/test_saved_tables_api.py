"""Tables Bella saves: kept with the conversation, scanned, reused, and deleted with their
conversation or with any dataset they came from. Real runner, Postgres and MinIO."""

import io
import uuid
from typing import Any

import pandas as pd
import pytest
from sqlalchemy import select

from app.agent.datasets import TableNotSavedError
from app.db.models import Message, MessageRole, SavedTable, WorkspaceRole
from app.executor import TableFile
from app.services.saved_tables import SavedTableStore
from tests.fakes import answer, tool_call
from tests.integration.chat import ask, new_conversation, scripted, upload
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

CLAIMS = (
    b"insured_name,region,amount\n"
    b"Jane Wanjiru,Nairobi,100\n"
    b"Peter Otieno,Mombasa,..\n"
    b"Mary Akinyi,Nairobi,250\n"
)
SAVE = """\
clean = df_claims.assign(amount=pd.to_numeric(df_claims['amount'], errors='coerce')).dropna()
clean = clean.rename(columns={'insured_name': 'who'})
save_table(clean, 'claims_clean', 'claims with numeric amounts')
print(len(clean))"""


def _events(events: list[tuple[str, dict[str, Any]]], name: str) -> list[dict[str, Any]]:
    return [data for event, data in events if event == name]


async def _saved_tables(live: LiveApp) -> list[SavedTable]:
    async with live.session_factory() as session:
        return list((await session.execute(select(SavedTable))).scalars())


async def test_a_saved_table_is_scanned_listed_and_used_by_later_answers(live: LiveApp) -> None:
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])

    first = scripted(tool_call("run_python", code=SAVE), answer("Kept 2 claims."))
    async with live.client(first) as client:
        events = await ask(client, conversation_id, "Clean the claims")
    [saved] = _events(events, "table_saved")
    assert (saved["name"], saved["variable"], saved["rows"]) == (
        "claims_clean",
        "df_claims_clean",
        2,
    )
    # "who" holds the insured names: lineage marks it, though its name says nothing.
    assert saved["personal_data"] == ["PERSON"]

    later = scripted(
        tool_call("run_python", code="print(df_claims_clean['amount'].sum())"),
        answer("The total is 350."),
    )
    async with live.client(later) as client:
        events = await ask(client, conversation_id, "What is the total?")
        listed = await client.get(f"/api/v1/conversations/{conversation_id}/tables")
    [result] = _events(events, "tool_result")
    assert result["output"].startswith("Output:\n350.0"), result["output"]
    assert listed.status_code == 200, listed.text
    [table] = listed.json()["items"]
    assert table["name"] == "claims_clean"
    assert table["description"] == "claims with numeric amounts"
    assert table["columns"] == ["who", "region", "amount"]
    assert (table["row_count"], table["personal_data"]) == (2, ["PERSON"])


async def test_deleting_a_source_dataset_deletes_tables_made_from_it(live: LiveApp) -> None:
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])
    async with live.client(scripted(tool_call("run_python", code=SAVE), answer("Kept 2."))) as c:
        await ask(c, conversation_id, "Clean the claims")
    [table] = await _saved_tables(live)
    assert await live.storage.exists(table.parquet_storage_key)

    async with live.client(None) as client:
        deleted = await client.delete(f"/api/v1/datasets/{dataset_id}")
        listed = await client.get(f"/api/v1/conversations/{conversation_id}/tables")

    assert deleted.status_code == 204, deleted.text
    assert listed.json()["items"] == []
    assert not await live.storage.exists(table.parquet_storage_key)


async def test_tables_are_deleted_by_the_conversations_creator_only(live: LiveApp) -> None:
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])
    async with live.client(scripted(tool_call("run_python", code=SAVE), answer("Kept 2."))) as c:
        await ask(c, conversation_id, "Clean the claims")
    [table] = await _saved_tables(live)
    admin = await live.add_user(WorkspaceRole.ADMIN, "admin@example.com")
    url = f"/api/v1/conversations/{conversation_id}/tables/{table.id}"

    async with live.client(None, as_user=admin) as client:
        seen = await client.get(f"/api/v1/conversations/{conversation_id}/tables")
        refused = await client.delete(url)
    async with live.client(None) as client:
        deleted = await client.delete(url)
        again = await client.delete(url)

    assert [t["name"] for t in seen.json()["items"]] == ["claims_clean"]
    assert refused.status_code == 403, refused.text
    assert deleted.status_code == 204, deleted.text
    assert again.status_code == 404
    assert await _saved_tables(live) == []
    assert not await live.storage.exists(table.parquet_storage_key)


async def test_deleting_the_conversation_deletes_its_tables(live: LiveApp) -> None:
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])
    async with live.client(scripted(tool_call("run_python", code=SAVE), answer("Kept 2."))) as c:
        await ask(c, conversation_id, "Clean the claims")
    [table] = await _saved_tables(live)

    async with live.client(None) as client:
        deleted = await client.delete(f"/api/v1/conversations/{conversation_id}")

    assert deleted.status_code == 204, deleted.text
    assert await _saved_tables(live) == []
    assert not await live.storage.exists(table.parquet_storage_key)


async def _conversation_with_dataset(live: LiveApp) -> tuple[uuid.UUID, uuid.UUID]:
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])
    return uuid.UUID(conversation_id), uuid.UUID(dataset_id)


def _parquet(rows: int) -> TableFile:
    buffer = io.BytesIO()
    pd.DataFrame({"n": list(range(rows))}).to_parquet(buffer)
    return TableFile("numbers", "a column of numbers", buffer.getvalue())


async def _keep(
    live: LiveApp,
    table: TableFile,
    conversation_id: uuid.UUID,
    sources: set[uuid.UUID],
    *,
    limit: int | None = None,
) -> SavedTable:
    settings = live.settings
    if limit is not None:
        settings = settings.model_copy(update={"agent_saved_tables_max": limit})
    store = SavedTableStore(live.session_factory, live.storage, settings, live.detector)
    return await store.save(
        table,
        workspace_id=live.workspace_id,
        conversation_id=conversation_id,
        user_message_id=None,
        sources=sources,
        known={},
    )


async def test_saving_a_name_again_replaces_the_table(live: LiveApp) -> None:
    conversation_id, dataset_id = await _conversation_with_dataset(live)

    first = await _keep(live, _parquet(3), conversation_id, {dataset_id})
    second = await _keep(live, _parquet(5), conversation_id, {dataset_id})

    assert second.id == first.id
    assert second.row_count == 5
    assert not await live.storage.exists(first.parquet_storage_key)
    assert await live.storage.exists(second.parquet_storage_key)


async def test_tables_are_refused_past_the_limit_or_from_deleted_data(live: LiveApp) -> None:
    conversation_id, dataset_id = await _conversation_with_dataset(live)
    await _keep(live, _parquet(1), conversation_id, {dataset_id}, limit=1)
    other = TableFile("other", "", _parquet(1).data)
    broken = TableFile("broken", "", b"PAR1 garbage PAR1")

    with pytest.raises(TableNotSavedError, match="already keeps 1 tables"):
        await _keep(live, other, conversation_id, {dataset_id}, limit=1)
    with pytest.raises(TableNotSavedError, match="has been deleted"):
        await _keep(live, _parquet(2), conversation_id, {uuid.uuid4()}, limit=1)
    with pytest.raises(TableNotSavedError):
        await _keep(live, broken, conversation_id, set(), limit=1)

    [table] = await _saved_tables(live)
    assert table.row_count == 1  # the refused replacement left the table as it was


async def test_the_answer_that_saved_a_table_is_recorded(live: LiveApp) -> None:
    conversation_id, _ = await _conversation_with_dataset(live)
    async with live.client(scripted(tool_call("run_python", code=SAVE), answer("Kept 2."))) as c:
        await ask(c, str(conversation_id), "Clean the claims")
    async with live.session_factory() as session:
        question = (
            await session.execute(
                select(Message).where(
                    Message.conversation_id == conversation_id, Message.role == MessageRole.USER
                )
            )
        ).scalar_one()
    [table] = await _saved_tables(live)

    assert table.user_message_id == question.id
