"""DatasetService (the API side of uploads) with in-memory storage, records and queue."""

import uuid
from dataclasses import dataclass

import pytest

from app.core.config import Settings
from app.core.errors import NotFoundError, PayloadTooLargeError, UnsupportedMediaTypeError
from app.db.models import Dataset, DatasetStatus, WorkspaceRole
from app.services.dataset_processing import DATASET_JOB
from app.services.datasets import DatasetService
from app.services.workspaces import WorkspaceContext
from tests.fakes import (
    FakeAudit,
    FakeDatasetRecords,
    FakeIncomingFile,
    FakeJobs,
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
    jobs: FakeJobs


@pytest.fixture
def harness(settings: Settings) -> Harness:
    storage, records, transaction = FakeStorage(), FakeDatasetRecords(), FakeTransaction()
    audit, jobs = FakeAudit(), FakeJobs()
    service = DatasetService(records, storage, transaction, settings, audit, jobs)
    return Harness(service, storage, records, transaction, audit, jobs)


async def test_upload_stores_original_and_queues_processing(harness: Harness) -> None:
    group_id, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("dir/../balance.csv", CSV, "text/csv")
    )

    assert dataset.status is DatasetStatus.PROCESSING
    assert dataset.name == "balance"
    assert dataset.original_filename == "balance.csv"
    assert dataset.upload_group_id == group_id
    assert dataset.created_by == WORKSPACE.user_id
    assert harness.storage.objects == {dataset.original_storage_key: CSV}
    assert (dataset.original_storage_key or "").startswith(f"workspaces/{WORKSPACE.id}/")
    assert harness.jobs.enqueued == [
        (
            DATASET_JOB,
            {"dataset_id": str(dataset.id)},
            harness.service._settings.dataset_job_max_attempts,
        )
    ]
    [event] = harness.audit.events
    assert event["action"] == "dataset.uploaded"
    assert event["details"]["dataset_ids"] == [str(dataset.id)]
    assert harness.transaction.commits == 1


async def test_custom_name_is_used(harness: Harness) -> None:
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("x.csv", CSV, "text/csv"), name="Household balance sheet"
    )
    assert dataset.name == "Household balance sheet"


async def test_excel_has_its_own_lower_size_limit(harness: Harness, settings: Settings) -> None:
    harness.service._settings = settings.model_copy(update={"max_xlsx_upload_bytes": 10})

    with pytest.raises(PayloadTooLargeError, match="export the sheet as CSV"):
        await harness.service.upload(
            WORKSPACE, FakeIncomingFile("big.xlsx", b"PK\x03\x04" + b"x" * 100)
        )
    assert harness.storage.objects == {}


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
    assert harness.jobs.enqueued == []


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
    assert harness.jobs.enqueued == []


async def test_failed_commit_removes_the_stored_original(harness: Harness) -> None:
    async def failing_commit() -> None:
        raise ConnectionError("database went away")

    harness.transaction.commit = failing_commit  # type: ignore[method-assign]

    with pytest.raises(ConnectionError):
        await harness.service.upload(WORKSPACE, FakeIncomingFile("a.csv", CSV, "text/csv"))

    assert harness.storage.objects == {}
    assert harness.transaction.rollbacks == 1


def _sheet(group: uuid.UUID, original: str, parquet: str) -> Dataset:
    return Dataset(
        id=uuid.uuid4(),
        workspace_id=WORKSPACE.id,
        name="book",
        original_filename="book.xlsx",
        content_type="application/octet-stream",
        size_bytes=1,
        upload_group_id=group,
        original_storage_key=original,
        parquet_storage_key=parquet,
        status=DatasetStatus.READY,
    )


async def test_delete_keeps_shared_original_until_last_sheet_is_gone(harness: Harness) -> None:
    group = uuid.uuid4()
    first, second = _sheet(group, "orig", "p1"), _sheet(group, "orig", "p2")
    for dataset in (first, second):
        harness.records.add(dataset)
    harness.storage.objects.update({"orig": b"x", "p1": b"1", "p2": b"2"})

    await harness.service.delete(WORKSPACE, first.id)
    assert set(harness.storage.objects) == {"orig", "p2"}

    await harness.service.delete(WORKSPACE, second.id)
    assert harness.storage.objects == {}
    assert [e["action"] for e in harness.audit.events] == ["dataset.deleted", "dataset.deleted"]


async def test_datasets_of_another_workspace_are_not_found(harness: Harness) -> None:
    _, [dataset] = await harness.service.upload(
        WORKSPACE, FakeIncomingFile("a.csv", CSV, "text/csv")
    )
    other = WorkspaceContext(id=uuid.uuid4(), user_id=WORKSPACE.user_id, role=WorkspaceRole.OWNER)

    with pytest.raises(NotFoundError):
        await harness.service.get(other, dataset.id)
    with pytest.raises(NotFoundError):
        await harness.service.delete(other, dataset.id)
