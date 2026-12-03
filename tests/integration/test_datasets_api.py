"""Dataset upload and processing end to end: API, job queue, worker, Postgres and MinIO."""

import io
import uuid
from typing import Any

import pandas as pd
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.models import Dataset, Job, JobStatus
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CSV = b"Year,Household net worth ($m)\n2007,949278\n2025,2616621\n2026,..\n"


async def _upload(
    client: AsyncClient, filename: str, data: bytes, content_type: str
) -> list[dict[str, Any]]:
    response = await client.post("/api/v1/datasets", files={"file": (filename, data, content_type)})
    assert response.status_code == 202, response.text
    datasets: list[dict[str, Any]] = response.json()["datasets"]
    return datasets


async def test_upload_is_processed_by_a_worker(live: LiveApp) -> None:
    async with live.client(None) as client:
        [accepted] = await _upload(client, "balance.csv", CSV, "text/csv")
        assert accepted["status"] == "processing"
        assert accepted["row_count"] is None

        assert await live.run_jobs() == 1

        detail = (await client.get(f"/api/v1/datasets/{accepted['id']}")).json()
    assert detail["status"] == "ready"
    assert detail["row_count"] == 3
    net_worth = detail["profile"]["columns"][1]
    assert net_worth["name"] == "Household net worth ($m)"
    assert net_worth["non_numeric_values"] == [".."]
    assert "original_storage_key" not in detail

    async with live.session_factory() as session:
        row = await session.get(Dataset, uuid.UUID(accepted["id"]))
    assert row is not None
    assert row.parquet_storage_key is not None
    assert await live.storage.exists(row.parquet_storage_key)


async def test_delete_removes_files(live: LiveApp) -> None:
    async with live.client(None) as client:
        [dataset] = await _upload(client, "a.csv", CSV, "text/csv")
        await live.run_jobs()
        async with live.session_factory() as session:
            row = await session.get(Dataset, uuid.UUID(dataset["id"]))
        assert row is not None
        keys = [k for k in (row.original_storage_key, row.parquet_storage_key) if k]

        response = await client.delete(f"/api/v1/datasets/{dataset['id']}")

        assert response.status_code == 204
        assert not any([await live.storage.exists(k) for k in keys])
        assert (await client.get(f"/api/v1/datasets/{dataset['id']}")).status_code == 404


async def test_workbook_sheets_become_datasets_sharing_the_original(live: LiveApp) -> None:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"a": [1, 2]}).to_excel(writer, sheet_name="Assets", index=False)
        pd.DataFrame({"b": [3]}).to_excel(writer, sheet_name="Debts", index=False)

    async with live.client(None) as client:
        [accepted] = await _upload(
            client, "book.xlsx", buffer.getvalue(), "application/octet-stream"
        )
        await live.run_jobs()
        listing = (await client.get("/api/v1/datasets")).json()["items"]

        by_name = {d["name"]: d for d in listing}
        assert set(by_name) == {"book - Assets", "book - Debts"}
        assert {d["upload_group_id"] for d in listing} == {accepted["upload_group_id"]}
        assert all(d["status"] == "ready" for d in listing)

        async with live.session_factory() as session:
            first = await session.get(Dataset, uuid.UUID(by_name["book - Assets"]["id"]))
        assert first is not None
        original = first.original_storage_key
        assert original is not None

        await client.delete(f"/api/v1/datasets/{by_name['book - Assets']['id']}")
        assert await live.storage.exists(original)
        await client.delete(f"/api/v1/datasets/{by_name['book - Debts']['id']}")
        assert not await live.storage.exists(original)


async def test_unparseable_file_ends_as_failed_dataset(live: LiveApp) -> None:
    async with live.client(None) as client:
        [dataset] = await _upload(client, "broken.json", b"{not json", "application/json")
        await live.run_jobs()
        detail = (await client.get(f"/api/v1/datasets/{dataset['id']}")).json()

    assert detail["status"] == "failed"
    assert detail["error_message"] == "Could not read the file as JSON."
    async with live.session_factory() as session:
        status = (await session.execute(select(Job.status))).scalar_one()
    assert status is JobStatus.SUCCEEDED  # the job did its work: a clear failure, no retries


async def test_dataset_deleted_before_processing_is_skipped(live: LiveApp) -> None:
    async with live.client(None) as client:
        [dataset] = await _upload(client, "a.csv", CSV, "text/csv")
        await client.delete(f"/api/v1/datasets/{dataset['id']}")
        assert await live.run_jobs() == 1
        listing = (await client.get("/api/v1/datasets")).json()
    assert listing["total"] == 0


async def test_rejected_upload_uses_error_envelope(live: LiveApp) -> None:
    async with live.client(None) as client:
        response = await client.post(
            "/api/v1/datasets", files={"file": ("evil.exe", b"MZ", "application/octet-stream")}
        )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_media_type"
