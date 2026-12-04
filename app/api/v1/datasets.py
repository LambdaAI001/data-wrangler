"""Dataset endpoints: upload, list, inspect, delete."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from app.api.deps import (
    ConnectionServiceDep,
    DatasetReader,
    DatasetServiceDep,
    DatasetWriter,
    GlossaryServiceDep,
    limit_uploads,
)
from app.schemas.connections import DatasetImport
from app.schemas.datasets import DatasetDetail, DatasetList, DatasetRead, DatasetUploadResponse
from app.schemas.glossary import ColumnNotesUpdate

router = APIRouter(prefix="/datasets", tags=["datasets"])


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DatasetUploadResponse,
    dependencies=[Depends(limit_uploads)],
)
async def upload_dataset(
    workspace: DatasetWriter,
    service: DatasetServiceDep,
    file: Annotated[UploadFile, File(description="CSV, Excel (.xlsx), JSON or Parquet")],
    name: Annotated[str | None, Form(max_length=200)] = None,
) -> DatasetUploadResponse:
    """Upload a file for processing (202). Poll ``GET /datasets/{id}`` until its status is
    ``ready`` or ``failed`` (with a reason). Each Excel sheet becomes its own dataset; the
    extra sheets share the returned ``upload_group_id``."""
    group_id, datasets = await service.upload(workspace, file, name)
    return DatasetUploadResponse(
        upload_group_id=group_id,
        datasets=[DatasetRead.model_validate(dataset) for dataset in datasets],
    )


@router.post(
    "/import",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DatasetRead,
    dependencies=[Depends(limit_uploads)],
)
async def import_dataset(
    payload: DatasetImport, workspace: DatasetWriter, connections: ConnectionServiceDep
) -> DatasetRead:
    """Import a read-only query's result from a saved connection as a dataset (202).
    Poll ``GET /datasets/{id}`` until it is ``ready`` or ``failed``."""
    dataset = await connections.start_import(
        workspace, payload.connection_id, payload.name, payload.query
    )
    return DatasetRead.model_validate(dataset)


@router.post(
    "/{dataset_id}/refresh",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DatasetRead,
    dependencies=[Depends(limit_uploads)],
)
async def refresh_dataset(
    dataset_id: uuid.UUID,
    workspace: DatasetWriter,
    service: DatasetServiceDep,
    connections: ConnectionServiceDep,
) -> DatasetRead:
    """Re-run an imported dataset's query to take a fresh snapshot (202)."""
    dataset = await connections.refresh(workspace, await service.get(workspace, dataset_id))
    return DatasetRead.model_validate(dataset)


@router.get("", response_model=DatasetList)
async def list_datasets(
    workspace: DatasetReader,
    service: DatasetServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DatasetList:
    items, total = await service.list(workspace, limit=limit, offset=offset)
    return DatasetList(
        items=[DatasetRead.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{dataset_id}", response_model=DatasetDetail)
async def get_dataset(
    dataset_id: uuid.UUID, workspace: DatasetReader, service: DatasetServiceDep
) -> DatasetDetail:
    return DatasetDetail.model_validate(await service.get(workspace, dataset_id))


@router.put("/{dataset_id}/column-notes", response_model=DatasetDetail)
async def set_column_notes(
    dataset_id: uuid.UUID,
    payload: ColumnNotesUpdate,
    workspace: DatasetWriter,
    service: DatasetServiceDep,
    glossary: GlossaryServiceDep,
) -> DatasetDetail:
    """Describe what columns mean (replaces all descriptions). Bella reads them with the
    dataset's profile and follows them over its own assumptions."""
    dataset = await service.get(workspace, dataset_id)
    return DatasetDetail.model_validate(
        await glossary.set_column_notes(workspace, dataset, payload.notes)
    )


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: uuid.UUID, workspace: DatasetWriter, service: DatasetServiceDep
) -> None:
    await service.delete(workspace, dataset_id)
