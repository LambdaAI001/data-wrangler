"""Database connections. Managing them needs an admin or owner; anyone can list them."""

import uuid

from fastapi import APIRouter, status

from app.api.deps import ConnectionServiceDep, CurrentWorkspace
from app.schemas.connections import ConnectionCreate, ConnectionRead, ConnectionUpdate
from app.services.connections import ConnectionInput

router = APIRouter(prefix="/connections", tags=["connections"])


@router.get("", response_model=list[ConnectionRead])
async def list_connections(
    workspace: CurrentWorkspace, service: ConnectionServiceDep
) -> list[ConnectionRead]:
    return [ConnectionRead.model_validate(c) for c in await service.list(workspace)]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ConnectionRead)
async def create_connection(
    payload: ConnectionCreate, workspace: CurrentWorkspace, service: ConnectionServiceDep
) -> ConnectionRead:
    """Save a connection. Use an account with read-only rights. The host must resolve to a
    public address unless an operator has allowlisted it."""
    connection = await service.create(workspace, ConnectionInput(**payload.model_dump()))
    return ConnectionRead.model_validate(connection)


@router.get("/{connection_id}", response_model=ConnectionRead)
async def get_connection(
    connection_id: uuid.UUID, workspace: CurrentWorkspace, service: ConnectionServiceDep
) -> ConnectionRead:
    return ConnectionRead.model_validate(await service.get(workspace, connection_id))


@router.patch("/{connection_id}", response_model=ConnectionRead)
async def update_connection(
    connection_id: uuid.UUID,
    payload: ConnectionUpdate,
    workspace: CurrentWorkspace,
    service: ConnectionServiceDep,
) -> ConnectionRead:
    changes = payload.model_dump(exclude_unset=True)
    connection = await service.update(workspace, connection_id, changes)
    return ConnectionRead.model_validate(connection)


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_id: uuid.UUID, workspace: CurrentWorkspace, service: ConnectionServiceDep
) -> None:
    """Datasets imported from it keep their data but can no longer be refreshed."""
    await service.delete(workspace, connection_id)


@router.post("/{connection_id}/test", status_code=status.HTTP_204_NO_CONTENT)
async def test_connection(
    connection_id: uuid.UUID, workspace: CurrentWorkspace, service: ConnectionServiceDep
) -> None:
    """Connect and run SELECT 1. A 400 carries the database's error message."""
    await service.test(workspace, connection_id)
