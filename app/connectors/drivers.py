"""Running a read-only query on Postgres, MySQL or SQL Server, yielding rows in batches.

Synchronous DB-API drivers run in a worker thread (callers use ``anyio.to_thread``):
psycopg, PyMySQL and pymssql. Each connection opens to the address the egress check
approved, uses a read-only transaction where the database supports one, and has a
statement timeout.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from app.db.models import ConnectionKind


@dataclass(frozen=True, slots=True)
class ConnectionSpec:
    kind: ConnectionKind
    address: str
    """The IP address the egress check approved (not the hostname)."""
    port: int
    database: str
    username: str
    password: str
    connect_timeout_s: int
    query_timeout_s: int
    options: dict[str, Any] = field(default_factory=dict)


class QueryFailedError(Exception):
    """The database rejected or could not run the query. The message is user-safe."""


@contextmanager
def open_cursor(spec: ConnectionSpec) -> Iterator[Any]:
    """A cursor inside a read-only transaction (Postgres, MySQL) with a statement timeout."""
    connection: Any
    try:
        match spec.kind:
            case ConnectionKind.POSTGRES:
                import psycopg

                connection = psycopg.connect(
                    host=spec.address,
                    port=spec.port,
                    dbname=spec.database,
                    user=spec.username,
                    password=spec.password,
                    connect_timeout=spec.connect_timeout_s,
                    sslmode=spec.options.get("sslmode", "prefer"),
                    options=f"-c statement_timeout={spec.query_timeout_s * 1000}",
                    application_name="bella-import",
                )
                connection.read_only = True
            case ConnectionKind.MYSQL:
                import pymysql

                connection = pymysql.connect(
                    host=spec.address,
                    port=spec.port,
                    database=spec.database,
                    user=spec.username,
                    password=spec.password,
                    connect_timeout=spec.connect_timeout_s,
                    read_timeout=spec.query_timeout_s,
                    cursorclass=pymysql.cursors.SSCursor,  # streams instead of buffering
                    ssl={} if spec.options.get("ssl") else None,
                )
                with connection.cursor() as setup:
                    setup.execute(f"SET SESSION MAX_EXECUTION_TIME = {spec.query_timeout_s * 1000}")
                    setup.execute("START TRANSACTION READ ONLY")
            case ConnectionKind.SQLSERVER:
                import pymssql

                # SQL Server has no read-only transaction: the account must be read-only.
                connection = pymssql.connect(
                    server=spec.address,
                    port=str(spec.port),
                    database=spec.database,
                    user=spec.username,
                    password=spec.password,
                    login_timeout=spec.connect_timeout_s,
                    timeout=spec.query_timeout_s,
                    appname="bella-import",
                )
    except Exception as exc:
        raise QueryFailedError(_describe(exc, "Could not connect to the database")) from exc
    try:
        cursor = connection.cursor()
        try:
            yield cursor
        finally:
            cursor.close()
    finally:
        try:
            connection.rollback()  # never commit anything
        finally:
            connection.close()


def query_batches(
    spec: ConnectionSpec, query: str, batch_rows: int, max_rows: int
) -> Iterator[tuple[list[str], list[tuple[Any, ...]]]]:
    """Yield (column names, rows) batches. Raises QueryFailedError past ``max_rows``."""
    with open_cursor(spec) as cursor:
        try:
            cursor.execute(query)
            columns = [d[0] for d in cursor.description or []]
            if not columns:
                raise QueryFailedError("The query returned no columns.")
            total = 0
            while rows := cursor.fetchmany(batch_rows):
                total += len(rows)
                if total > max_rows:
                    raise QueryFailedError(
                        f"The query returned more than {max_rows:,} rows. "
                        "Add a LIMIT or aggregate in SQL."
                    )
                yield columns, [tuple(r) for r in rows]
        except QueryFailedError:
            raise
        except Exception as exc:
            raise QueryFailedError(_describe(exc, "The query failed")) from exc


def test_connection(spec: ConnectionSpec) -> None:
    with open_cursor(spec) as cursor:
        try:
            cursor.execute("SELECT 1")
            cursor.fetchall()
        except Exception as exc:
            raise QueryFailedError(_describe(exc, "The connection test failed")) from exc


def _describe(exc: Exception, prefix: str) -> str:
    """The database's own message is useful to the user (syntax errors, permissions);
    it never contains Bella's secrets, only what the user's database reports."""
    detail = str(exc).strip().splitlines()[0][:300] if str(exc).strip() else type(exc).__name__
    return f"{prefix}: {detail}"
