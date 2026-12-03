"""Database connections and imports end to end, with the compose Postgres as the
'customer' database (allowlisted, as an operator would for an internal host)."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.connectors.secrets import generate_key
from app.db.models import Dataset, WorkspaceRole
from tests.integration.conftest import TEST_DATABASE_URL
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CUSTOMER_DB = "customer_test"


@pytest.fixture
async def customer_db() -> AsyncIterator[dict[str, Any]]:
    """A separate database with a small sales table, standing in for a customer's."""
    url = make_url(TEST_DATABASE_URL)
    admin = create_async_engine(
        url.set(database="postgres"), poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    async with admin.connect() as connection:
        await connection.execute(text(f'DROP DATABASE IF EXISTS "{CUSTOMER_DB}" WITH (FORCE)'))
        await connection.execute(text(f'CREATE DATABASE "{CUSTOMER_DB}"'))
    await admin.dispose()
    customer = create_async_engine(url.set(database=CUSTOMER_DB), poolclass=NullPool)
    async with customer.begin() as connection:
        await connection.execute(text("CREATE TABLE sales (region text, amount numeric(10,2))"))
        await connection.execute(
            text("INSERT INTO sales VALUES ('North', 120.50), ('South', 80), ('East', NULL)")
        )
        await connection.execute(text("CREATE SEQUENCE ticket"))
    yield {
        "kind": "postgres",
        "host": "localhost",
        "port": url.port or 5432,
        "database": CUSTOMER_DB,
        "username": url.username,
        "password": url.password,
    }
    async with customer.begin() as connection:
        await connection.execute(text("DROP TABLE IF EXISTS sales"))
    await customer.dispose()


@pytest.fixture
def connected(live: LiveApp) -> LiveApp:
    live.settings = live.settings.model_copy(
        update={
            "secrets_keys": [SecretStr(generate_key())],
            "connection_allowed_hosts": ["localhost"],
        }
    )
    return live


async def _create(client: Any, details: dict[str, Any], name: str = "warehouse") -> dict[str, Any]:
    response = await client.post("/api/v1/connections", json={"name": name, **details})
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def test_connection_lifecycle_never_exposes_the_password(
    connected: LiveApp, customer_db: dict[str, Any]
) -> None:
    viewer = await connected.add_user(WorkspaceRole.VIEWER, "vera@example.com")
    member = await connected.add_user(WorkspaceRole.MEMBER, "mia@example.com")
    async with connected.client(None) as owner:
        created = await _create(owner, customer_db)
        tested = await owner.post(f"/api/v1/connections/{created['id']}/test")
        bad = await owner.patch(
            f"/api/v1/connections/{created['id']}", json={"password": "wrong-password"}
        )
        tested_bad = await owner.post(f"/api/v1/connections/{created['id']}/test")
        audit = (await owner.get(f"/api/v1/workspaces/{connected.workspace_id}/audit-events")).text
    async with connected.client(None, as_user=viewer) as client:
        listed = await client.get("/api/v1/connections")
    async with connected.client(None, as_user=member) as client:
        member_create = await client.post(
            "/api/v1/connections", json={"name": "mine", **customer_db}
        )

    assert "password" not in created
    assert tested.status_code == 204
    assert bad.status_code == 200
    assert tested_bad.status_code == 400
    assert "authentication failed" in tested_bad.json()["error"]["message"].lower()
    assert [c["name"] for c in listed.json()] == ["warehouse"]
    assert member_create.status_code == 403
    assert customer_db["password"] not in audit
    assert "wrong-password" not in audit


async def test_internal_hosts_are_blocked_unless_allowlisted(
    live: LiveApp, customer_db: dict[str, Any]
) -> None:
    live.settings = live.settings.model_copy(update={"secrets_keys": [SecretStr(generate_key())]})
    async with live.client(None) as owner:
        response = await owner.post("/api/v1/connections", json={"name": "x", **customer_db})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "connection_host_not_allowed"


async def test_connections_need_an_encryption_key(
    live: LiveApp, customer_db: dict[str, Any]
) -> None:
    live.settings = live.settings.model_copy(update={"connection_allowed_hosts": ["localhost"]})
    async with live.client(None) as owner:
        response = await owner.post("/api/v1/connections", json={"name": "x", **customer_db})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "secrets_not_configured"


async def test_import_refresh_and_delete(connected: LiveApp, customer_db: dict[str, Any]) -> None:
    async with connected.client(None) as owner:
        connection = await _create(owner, customer_db)
        started = await owner.post(
            "/api/v1/datasets/import",
            json={
                "connection_id": connection["id"],
                "name": "Sales",
                "query": "SELECT region, amount FROM sales ORDER BY region",
            },
        )
        assert started.status_code == 202, started.text
        dataset_id = started.json()["id"]
        assert started.json()["status"] == "processing"
        await connected.run_jobs()
        first = (await owner.get(f"/api/v1/datasets/{dataset_id}")).json()

        async with connected.session_factory() as session:
            row = await session.get(Dataset, uuid.UUID(dataset_id))
        assert row is not None
        first_key = row.parquet_storage_key
        assert first_key is not None

        customer = create_async_engine(
            make_url(TEST_DATABASE_URL).set(database=CUSTOMER_DB), poolclass=NullPool
        )
        async with customer.begin() as db:
            await db.execute(text("INSERT INTO sales VALUES ('West', 50)"))
        await customer.dispose()

        refreshed = await owner.post(f"/api/v1/datasets/{dataset_id}/refresh")
        await connected.run_jobs()
        second = (await owner.get(f"/api/v1/datasets/{dataset_id}")).json()
        deleted = await owner.delete(f"/api/v1/connections/{connection['id']}")
        orphan_refresh = await owner.post(f"/api/v1/datasets/{dataset_id}/refresh")
        still_there = await owner.get(f"/api/v1/datasets/{dataset_id}")

    assert first["status"] == "ready"
    assert first["connection_id"] == connection["id"]
    assert first["row_count"] == 3
    assert first["source_query"].startswith("SELECT region")
    assert [c["name"] for c in first["profile"]["columns"]] == ["region", "amount"]
    assert refreshed.status_code == 202
    assert second["status"] == "ready"
    assert second["row_count"] == 4
    assert not await connected.storage.exists(first_key)  # old snapshot removed
    assert deleted.status_code == 204
    assert orphan_refresh.status_code == 400
    assert still_there.json()["row_count"] == 4  # imported data outlives the connection


@pytest.mark.parametrize(
    "query", ["DELETE FROM sales", "SELECT 1; DROP TABLE sales", "UPDATE sales SET amount = 0"]
)
async def test_write_queries_are_rejected_before_running(
    connected: LiveApp, customer_db: dict[str, Any], query: str
) -> None:
    async with connected.client(None) as owner:
        connection = await _create(owner, customer_db)
        response = await owner.post(
            "/api/v1/datasets/import",
            json={"connection_id": connection["id"], "name": "x", "query": query},
        )
    assert response.status_code == 400


async def test_database_enforces_read_only_and_errors_reach_the_user(
    connected: LiveApp, customer_db: dict[str, Any]
) -> None:
    # nextval() writes; it passes the keyword check but the read-only transaction stops it.
    async with connected.client(None) as owner:
        connection = await _create(owner, customer_db)
        sneaky = await owner.post(
            "/api/v1/datasets/import",
            json={
                "connection_id": connection["id"],
                "name": "x",
                "query": "SELECT nextval('ticket')",
            },
        )
        typo = await owner.post(
            "/api/v1/datasets/import",
            json={"connection_id": connection["id"], "name": "y", "query": "SELECT * FROM salez"},
        )
        await connected.run_jobs()
        sneaky_result = (await owner.get(f"/api/v1/datasets/{sneaky.json()['id']}")).json()
        typo_result = (await owner.get(f"/api/v1/datasets/{typo.json()['id']}")).json()

    assert sneaky_result["status"] == "failed"
    assert "read-only transaction" in sneaky_result["error_message"]
    assert typo_result["status"] == "failed"
    assert 'relation "salez" does not exist' in typo_result["error_message"]
