"""Sandbox sessions: the server's /v1/sessions API and the API's SandboxSession, in-process.

The server runs with its lifespan (warm processes, the idle-session reaper, shutdown).
"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import pandas as pd
import pytest
from pydantic import SecretStr

from app.executor import StatelessSession
from app.executor.sandbox import SandboxExecutor, SandboxSession
from app.sandbox.server import SandboxSettings, create_app

pytestmark = pytest.mark.anyio

TOKEN = "test-sandbox-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

Sandbox = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def sandbox() -> Sandbox:
    @asynccontextmanager
    async def start(**overrides: Any) -> AsyncIterator[httpx.AsyncClient]:
        settings = SandboxSettings(token=SecretStr(TOKEN), log_json=False, **overrides)
        app = create_app(settings)
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://sandbox") as client,
        ):
            yield client

    return start


def executor_for(http: httpx.AsyncClient, session_wait_s: float = 0.0) -> SandboxExecutor:
    return SandboxExecutor(
        http,
        "http://sandbox",
        TOKEN,
        max_artifacts=1,
        max_artifact_bytes=5_000_000,
        session_wait_s=session_wait_s,
    )


@pytest.fixture
def sales(tmp_path: Path) -> Path:
    path = tmp_path / "sales.parquet"
    pd.DataFrame({"amount": [10, 32]}).to_parquet(path)
    return path


async def test_runs_share_variables_and_datasets_travel_once(
    sandbox: Sandbox, sales: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with sandbox() as http:
        executor = executor_for(http)
        sent: list[list[str]] = []
        original = executor.execute_in_session

        async def recording(
            session_id: str, code: str, datasets: Any, timeout_s: float, rule: Any = None
        ) -> Any:
            sent.append(list(datasets))
            return await original(session_id, code, datasets, timeout_s, rule)

        monkeypatch.setattr(executor, "execute_in_session", recording)
        async with executor.session() as session:
            first = await session.execute(
                "total = int(df_sales.amount.sum())", {"df_sales": sales}, 30
            )
            second = await session.execute("print(total, len(df_sales))", {"df_sales": sales}, 30)

    assert first.ok, first.error
    assert second.ok, second.error
    assert second.stdout.strip() == "42 2"
    assert sent == [["df_sales"], []]  # uploaded with the first run only


async def test_an_answer_that_runs_no_code_leases_nothing(sandbox: Sandbox) -> None:
    async with sandbox(sessions=1) as http:
        async with executor_for(http).session():
            pass
        # The only session is still free.
        response = await http.post("/v1/sessions", json={"wait_s": 0}, headers=AUTH)

    assert response.status_code == 201


async def test_sessions_are_leased_one_per_answer(sandbox: Sandbox) -> None:
    async with sandbox(sessions=1) as http:
        first = await http.post("/v1/sessions", json={"wait_s": 0}, headers=AUTH)
        busy = await http.post("/v1/sessions", json={"wait_s": 0.2}, headers=AUTH)
        session_id = first.json()["session_id"]
        ended = await http.delete(f"/v1/sessions/{session_id}", headers=AUTH)
        again = await http.post("/v1/sessions", json={"wait_s": 0}, headers=AUTH)
        gone = await http.delete(f"/v1/sessions/{session_id}", headers=AUTH)

    assert first.status_code == 201
    assert busy.status_code == 503
    assert busy.json() == {"error": {"code": "no_session_available"}}
    assert ended.status_code == 204
    assert again.status_code == 201
    assert gone.status_code == 404


async def test_single_runs_still_run_while_every_session_is_taken(sandbox: Sandbox) -> None:
    async with sandbox(sessions=1) as http:
        leased = await http.post("/v1/sessions", json={"wait_s": 0}, headers=AUTH)
        result = await executor_for(http).execute("print('ok')", {}, 30)

    assert leased.status_code == 201
    assert result.ok, result.error
    assert result.stdout.strip() == "ok"


async def test_without_a_free_session_the_answer_runs_statelessly(
    sandbox: Sandbox, sales: Path
) -> None:
    async with sandbox(sessions=0) as http, executor_for(http).session() as session:
        first = await session.execute("x = 1\nprint(len(df_sales))", {"df_sales": sales}, 30)
        second = await session.execute("print(len(df_sales))", {}, 30)

    assert first.ok, first.error
    assert first.note == StatelessSession.NOTE
    assert first.stdout.strip() == "2"
    # Each run still gets the datasets named so far.
    assert second.ok, second.error
    assert second.note is None
    assert second.stdout.strip() == "2"


async def test_a_lost_session_is_reopened_and_reported(sandbox: Sandbox, sales: Path) -> None:
    async with sandbox() as http:
        executor = executor_for(http)
        session = SandboxSession(executor)
        try:
            await session.execute("kept = 1", {"df_sales": sales}, 30)
            assert session._id is not None
            await executor.close_session(session._id)  # as the reaper would

            after = await session.execute("print(len(df_sales), 'kept' in globals())", {}, 30)
        finally:
            await session.close()

    assert after.ok, after.error
    assert after.session_restarted
    assert after.stdout.strip() == "2 False"  # datasets sent again, variables gone


async def test_idle_sessions_are_ended(sandbox: Sandbox) -> None:
    async with sandbox(session_idle_s=0.2) as http:
        opened = await http.post("/v1/sessions", json={}, headers=AUTH)
        session_id = opened.json()["session_id"]
        await anyio.sleep(1.0)  # the reaper checks every idle_s / 4
        ended = await http.delete(f"/v1/sessions/{session_id}", headers=AUTH)
        # Its lease was returned.
        again = await http.post("/v1/sessions", json={"wait_s": 0}, headers=AUTH)

    assert ended.status_code == 404
    assert again.status_code == 201


async def test_session_endpoints_need_the_token(sandbox: Sandbox) -> None:
    async with sandbox() as http:
        opened = await http.post("/v1/sessions", json={})
        run = await http.post("/v1/sessions/anything/execute", files={"request": (None, "{}")})
        ended = await http.delete("/v1/sessions/anything")
        unknown = await http.post(
            "/v1/sessions/unknown/execute",
            files={"request": (None, '{"code": "1", "timeout_s": 5}')},
            headers=AUTH,
        )

    assert [opened.status_code, run.status_code, ended.status_code] == [401, 401, 401]
    assert unknown.status_code == 404
    assert unknown.json() == {"error": {"code": "session_not_found"}}
