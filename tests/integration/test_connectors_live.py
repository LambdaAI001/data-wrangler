"""Imports from MySQL and SQL Server, end to end against real servers.

Start them first (they are not part of the default stack):

    docker compose --profile connectors up -d mysql sqlserver

Each test is skipped when its server is not reachable.
"""

import socket
from collections.abc import Callable
from typing import Any

import pymssql
import pymysql
import pytest
from pydantic import SecretStr

from app.connectors.secrets import generate_key
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ROWS = [("North", 120.5), ("South", 80.0), ("East", None)]


def _reachable(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
    except OSError:
        return False
    return True


def _seed_mysql() -> dict[str, Any]:
    connection = pymysql.connect(
        host="127.0.0.1", port=3306, user="root", password="bella-test", database="customer_test"
    )
    with connection.cursor() as cursor:
        cursor.execute("DROP TABLE IF EXISTS sales")
        cursor.execute("CREATE TABLE sales (region VARCHAR(20), amount DECIMAL(10,2))")
        cursor.executemany("INSERT INTO sales VALUES (%s, %s)", ROWS)
    connection.commit()
    connection.close()
    return {
        "kind": "mysql",
        "host": "localhost",
        "port": 3306,
        "database": "customer_test",
        "username": "root",
        "password": "bella-test",
    }


def _seed_sqlserver() -> dict[str, Any]:
    admin = pymssql.connect(
        server="127.0.0.1", port="1433", user="sa", password="Bella-test-1", autocommit=True
    )
    with admin.cursor() as cursor:
        cursor.execute("IF DB_ID('customer_test') IS NULL CREATE DATABASE customer_test")
    admin.close()
    connection = pymssql.connect(
        server="127.0.0.1",
        port="1433",
        user="sa",
        password="Bella-test-1",
        database="customer_test",
    )
    with connection.cursor() as cursor:
        cursor.execute("IF OBJECT_ID('sales') IS NOT NULL DROP TABLE sales")
        cursor.execute("CREATE TABLE sales (region NVARCHAR(20), amount DECIMAL(10,2))")
        cursor.executemany("INSERT INTO sales VALUES (%s, %s)", ROWS)
    connection.commit()
    connection.close()
    return {
        "kind": "sqlserver",
        "host": "localhost",
        "port": 1433,
        "database": "customer_test",
        "username": "sa",
        "password": "Bella-test-1",
    }


SERVERS: dict[str, tuple[int, Callable[[], dict[str, Any]], str]] = {
    # kind: (port, seed function, fragment of the error for a missing table)
    "mysql": (3306, _seed_mysql, "doesn't exist"),
    "sqlserver": (1433, _seed_sqlserver, "Invalid object name"),
}


@pytest.mark.parametrize("kind", sorted(SERVERS))
async def test_import_from_live_database(live: LiveApp, kind: str) -> None:
    port, seed, missing_table_error = SERVERS[kind]
    if not _reachable(port):
        pytest.skip(f"{kind} is not running (docker compose --profile connectors up -d)")
    details = seed()
    live.settings = live.settings.model_copy(
        update={
            "secrets_keys": [SecretStr(generate_key())],
            "connection_allowed_hosts": ["localhost"],
        }
    )

    async with live.client(None) as owner:
        created = await owner.post("/api/v1/connections", json={"name": kind, **details})
        assert created.status_code == 201, created.text
        connection_id = created.json()["id"]
        tested = await owner.post(f"/api/v1/connections/{connection_id}/test")
        good = await owner.post(
            "/api/v1/datasets/import",
            json={
                "connection_id": connection_id,
                "name": "Sales",
                "query": "SELECT region, amount FROM sales ORDER BY region",
            },
        )
        bad = await owner.post(
            "/api/v1/datasets/import",
            json={"connection_id": connection_id, "name": "Typo", "query": "SELECT * FROM salez"},
        )
        await live.run_jobs()
        imported = (await owner.get(f"/api/v1/datasets/{good.json()['id']}")).json()
        failed = (await owner.get(f"/api/v1/datasets/{bad.json()['id']}")).json()

    assert tested.status_code == 204, tested.text
    assert imported["status"] == "ready", imported.get("error_message")
    assert imported["row_count"] == 3
    columns = {c["name"]: c for c in imported["profile"]["columns"]}
    assert set(columns) == {"region", "amount"}
    assert columns["amount"]["null_count"] == 1
    assert imported["profile"]["numeric_summary"]["amount"]["max"] == pytest.approx(120.5)
    assert failed["status"] == "failed"
    assert missing_table_error in failed["error_message"]
