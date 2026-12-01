"""Dataset API end to end against real Postgres and MinIO."""

import io
import uuid
from typing import Any

import pandas as pd
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dataset, Workspace
from app.infra.storage import ObjectStorage

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CSV = b"Year,Household net worth ($m)\n2007,949278\n2025,2616621\n2026,..\n"


async def _upload(
    client: AsyncClient, filename: str, data: bytes, content_type: str
) -> list[dict[str, Any]]:
    """Upload a file and return the created datasets."""
    response = await client.post("/api/v1/datasets", files={"file": (filename, data, content_type)})
    assert response.status_code == 201, response.text
    datasets: list[dict[str, Any]] = response.json()["datasets"]
    return datasets


async def test_upload_list_get_delete_csv(
    api_client: AsyncClient, db_session: AsyncSession, storage: ObjectStorage
) -> None:
    [created] = await _upload(api_client, "balance.csv", CSV, "text/csv")
    assert created["status"] == "ready"
    assert created["row_count"] == 3
    assert "original_storage_key" not in created

    listing = (await api_client.get("/api/v1/datasets")).json()
    assert listing["total"] == 1
    assert [item["id"] for item in listing["items"]] == [created["id"]]

    detail = (await api_client.get(f"/api/v1/datasets/{created['id']}")).json()
    net_worth = detail["profile"]["columns"][1]
    assert net_worth["name"] == "Household net worth ($m)"
    assert net_worth["non_numeric_values"] == [".."]

    row = await db_session.get(Dataset, uuid.UUID(created["id"]))
    assert row is not None
    assert row.parquet_storage_key is not None
    keys = [row.original_storage_key, row.parquet_storage_key]
    assert all([await storage.exists(key) for key in keys])

    response = await api_client.delete(f"/api/v1/datasets/{created['id']}")
    assert response.status_code == 204
    assert not any([await storage.exists(key) for key in keys])
    assert (await api_client.get(f"/api/v1/datasets/{created['id']}")).status_code == 404


async def test_workbook_original_survives_until_last_sheet_deleted(
    api_client: AsyncClient, db_session: AsyncSession, storage: ObjectStorage
) -> None:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"a": [1, 2]}).to_excel(writer, sheet_name="Assets", index=False)
        pd.DataFrame({"b": [3]}).to_excel(writer, sheet_name="Debts", index=False)
    first, second = await _upload(
        api_client, "book.xlsx", buffer.getvalue(), "application/octet-stream"
    )
    row = await db_session.get(Dataset, uuid.UUID(first["id"]))
    assert row is not None
    original = row.original_storage_key

    await api_client.delete(f"/api/v1/datasets/{first['id']}")
    assert await storage.exists(original)

    await api_client.delete(f"/api/v1/datasets/{second['id']}")
    assert not await storage.exists(original)


async def test_failed_parse_is_recorded(api_client: AsyncClient) -> None:
    [dataset] = await _upload(api_client, "broken.json", b"{not json", "application/json")
    assert dataset["status"] == "failed"
    assert dataset["error_message"] == "Could not read the file as JSON."


async def test_rejected_upload_uses_error_envelope(api_client: AsyncClient) -> None:
    response = await api_client.post(
        "/api/v1/datasets", files={"file": ("evil.exe", b"MZ", "application/octet-stream")}
    )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_media_type"


async def test_datasets_are_isolated_by_workspace(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    other = Workspace(name="Other")
    db_session.add(other)
    await db_session.flush()
    foreign = Dataset(
        workspace_id=other.id,
        name="secret",
        original_filename="secret.csv",
        content_type="text/csv",
        size_bytes=1,
        upload_group_id=uuid.uuid4(),
        original_storage_key="elsewhere",
    )
    db_session.add(foreign)
    await db_session.flush()

    assert (await api_client.get(f"/api/v1/datasets/{foreign.id}")).status_code == 404
    assert (await api_client.delete(f"/api/v1/datasets/{foreign.id}")).status_code == 404
    assert (await api_client.get("/api/v1/datasets")).json()["total"] == 0
