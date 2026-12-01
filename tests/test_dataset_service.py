"""DatasetService with in-memory storage and records."""

import io
import uuid
from dataclasses import dataclass

import pandas as pd
import pytest

from app.core.config import Settings
from app.core.errors import NotFoundError, UnsupportedMediaTypeError
from app.db.models import DatasetStatus, WorkspaceRole
from app.services.datasets import DatasetService
from app.services.workspaces import WorkspaceContext
from tests.fakes import (
    FakeAudit,
    FakeDatasetRecords,
    FakeIncomingFile,
    FakeStorage,
    FakeTransaction,
)

pytestmark = pytest.mark.anyio

WORKSPACE = WorkspaceContext(id=uuid.uuid4(), user_id=uuid.uuid4(), role=WorkspaceRole.MEMBER)
CSV = b"year,net_worth\n2007,949278\n2025,..\n"


@dataclass
class Harness:
    service: DatasetService
    storage: FakeStorage
    records: FakeDatasetRecords
    transaction: FakeTransaction
    audit: FakeAudit


@pytest.fixture
def harness(settings: Settings) -> Harness:
    storage, records, transaction, audit = (
        FakeStorage(),
        FakeDatasetRecords(),
        FakeTransaction(),
        FakeAudit(),
    )
    service = DatasetService(records, storage, transaction, settings, audit)
    return Harness(service, storage, records, transaction, audit)


def _workbook(**sheets: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    return buffer.getvalue()


async def test_csv_upload_stores_original_and_parquet(harness: Harness) -> None:
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("dir/../balance.csv", CSV, "text/csv")
    )

    assert dataset.status is DatasetStatus.READY
    assert dataset.name == "balance"
    assert dataset.original_filename == "balance.csv"
    assert (dataset.row_count, dataset.column_count) == (2, 2)
    assert dataset.profile is not None
    assert dataset.profile["columns"][1]["non_numeric_values"] == [".."]
    assert harness.storage.objects[dataset.original_storage_key] == CSV
    assert dataset.parquet_storage_key in harness.storage.objects
    assert dataset.original_storage_key.startswith(f"workspaces/{WORKSPACE.id}/")
    assert dataset.created_by == WORKSPACE.user_id
    [event] = harness.audit.events
    assert event["action"] == "dataset.uploaded"
    assert event["actor_id"] == WORKSPACE.user_id
    assert event["details"]["dataset_ids"] == [str(dataset.id)]
    assert harness.transaction.commits == 1


async def test_custom_name_is_used(harness: Harness) -> None:
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("x.csv", CSV, "text/csv"), name="Household balance sheet"
    )
    assert dataset.name == "Household balance sheet"


async def test_workbook_sheets_share_original_and_group(harness: Harness) -> None:
    data = _workbook(Assets=pd.DataFrame({"a": [1]}), Debts=pd.DataFrame({"b": [2]}))

    group_id, datasets = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("book.xlsx", data)
    )

    assert [d.name for d in datasets] == ["book - Assets", "book - Debts"]
    assert {d.upload_group_id for d in datasets} == {group_id}
    assert len({d.original_storage_key for d in datasets}) == 1
    assert len(harness.storage.objects) == 3  # one original + two parquet files


async def test_unparseable_file_is_recorded_as_failed(harness: Harness) -> None:
    # Passes the content check (zip signature) but is a truncated archive.
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("broken.xlsx", b"PK\x03\x04 truncated archive")
    )

    assert dataset.status is DatasetStatus.FAILED
    assert dataset.error_message == "Could not read the file as XLSX."
    assert dataset.parquet_storage_key is None
    assert dataset.original_storage_key in harness.storage.objects


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("renamed.xlsx", b"a,b\n1,2\n"),
        ("renamed.csv", b"MZ\x90\x00\x03 binary executable"),
        ("renamed.parquet", b"not parquet at all"),
    ],
)
async def test_content_must_match_extension(harness: Harness, filename: str, data: bytes) -> None:
    with pytest.raises(UnsupportedMediaTypeError, match="content does not match"):
        await harness.service.upload(WORKSPACE, FakeIncomingFile(filename, data))
    assert harness.storage.objects == {}


async def test_control_characters_are_stripped_from_filenames(harness: Harness) -> None:
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("sales\r\n\x1b[31m.csv", CSV, "text/csv")
    )
    assert dataset.original_filename == "sales[31m.csv"


async def test_invalid_upload_stores_nothing(harness: Harness) -> None:
    with pytest.raises(UnsupportedMediaTypeError):
        await harness.service.upload(WORKSPACE, FakeIncomingFile("x.exe", b"MZ"))

    assert harness.storage.objects == {}
    assert harness.records.rows == {}


async def test_storage_failure_rolls_back_and_removes_uploaded_objects(harness: Harness) -> None:
    harness.storage.fail_on_upload_file = True

    with pytest.raises(ConnectionError):
        await harness.service.upload(WORKSPACE, FakeIncomingFile("a.csv", CSV, "text/csv"))

    assert harness.storage.objects == {}
    assert harness.records.rows == {}
    assert harness.transaction.rollbacks == 1


async def test_delete_keeps_shared_original_until_last_sheet_is_gone(harness: Harness) -> None:
    data = _workbook(One=pd.DataFrame({"a": [1]}), Two=pd.DataFrame({"b": [2]}))
    _, [first, second] = await harness.service.upload(WORKSPACE, FakeIncomingFile("b.xlsx", data))

    await harness.service.delete(WORKSPACE, first.id)
    assert first.parquet_storage_key not in harness.storage.objects
    assert first.original_storage_key in harness.storage.objects

    await harness.service.delete(WORKSPACE, second.id)
    assert harness.storage.objects == {}
    assert [e["action"] for e in harness.audit.events] == [
        "dataset.uploaded",
        "dataset.deleted",
        "dataset.deleted",
    ]


async def test_datasets_of_another_workspace_are_not_found(harness: Harness) -> None:
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("a.csv", CSV, "text/csv")
    )
    other = WorkspaceContext(id=uuid.uuid4(), user_id=WORKSPACE.user_id, role=WorkspaceRole.OWNER)

    with pytest.raises(NotFoundError):
        await harness.service.get(other, dataset.id)
    with pytest.raises(NotFoundError):
        await harness.service.delete(other, dataset.id)
