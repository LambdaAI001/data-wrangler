"""The sandbox server and the API's SandboxExecutor, talking in-process.

Account separation (running code as sandbox-runner) only exists in the container; it is
checked against the real container by scripts/check_sandbox.py.
"""

import base64
import json
from collections.abc import AsyncIterator
from pathlib import Path

import anyio
import httpx
import pandas as pd
import pytest
from pydantic import SecretStr

from app.executor.sandbox import SandboxExecutor
from app.sandbox.server import SandboxSettings, create_app

pytestmark = pytest.mark.anyio

TOKEN = "test-sandbox-token"


@pytest.fixture
async def sandbox_http() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(SandboxSettings(token=SecretStr(TOKEN), max_artifacts=1, log_json=False))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://sandbox") as client:
        yield client


@pytest.fixture
def executor(sandbox_http: httpx.AsyncClient) -> SandboxExecutor:
    return SandboxExecutor(
        sandbox_http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=5_000_000
    )


async def test_runs_code_with_datasets_and_returns_charts(
    executor: SandboxExecutor, tmp_path: Path
) -> None:
    path = tmp_path / "sales.parquet"
    pd.DataFrame({"amount": [10, 32]}).to_parquet(path)

    result = await executor.execute(
        "print(df_sales['amount'].sum())\nplt.plot(df_sales['amount'])",
        {"df_sales": path},
        timeout_s=60,
    )

    assert result.ok, result.error
    assert result.stdout.splitlines()[0] == "42"
    [chart] = result.artifacts
    assert chart.data.startswith(b"\x89PNG")


async def test_errors_and_timeouts_come_back_as_results(executor: SandboxExecutor) -> None:
    failed = await executor.execute("1/0", {}, timeout_s=30)
    slow = await executor.execute("while True: pass", {}, timeout_s=2)

    assert failed.error is not None
    assert "ZeroDivisionError" in failed.error
    assert slow.timed_out


async def test_requests_need_the_token(sandbox_http: httpx.AsyncClient) -> None:
    payload = {"request": json.dumps({"code": "print(1)", "timeout_s": 5, "datasets": {}})}

    missing = await sandbox_http.post("/v1/execute", data=payload)
    wrong = await sandbox_http.post(
        "/v1/execute", data=payload, headers={"Authorization": "Bearer nope"}
    )

    assert missing.status_code == 401
    assert wrong.status_code == 401


async def test_malformed_requests_are_rejected(sandbox_http: httpx.AsyncClient) -> None:
    headers = {"Authorization": f"Bearer {TOKEN}"}
    bad_json = await sandbox_http.post("/v1/execute", data={"request": "{"}, headers=headers)
    bad_variable = await sandbox_http.post(
        "/v1/execute",
        data={
            "request": json.dumps(
                {"code": "1", "timeout_s": 5, "datasets": {"os.system('x')": "f"}}
            )
        },
        files={"f": ("a.parquet", b"PAR1", "application/octet-stream")},
        headers=headers,
    )
    assert bad_json.status_code == 400
    assert bad_variable.status_code == 400


async def test_unreachable_sandbox_is_reported_not_raised() -> None:
    def refuse(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as http:
        executor = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=1000
        )
        result = await executor.execute("print(1)", {}, timeout_s=5)

    assert result.error is not None
    assert "sandbox is unavailable" in result.error


async def test_connection_failures_are_retried_but_timeouts_are_not() -> None:
    calls = {"connect": 0, "timeout": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-scenario") == "timeout":
            calls["timeout"] += 1
            raise httpx.ReadTimeout("sandbox took too long")
        calls["connect"] += 1
        if calls["connect"] < 3:
            raise httpx.ConnectError("sandbox restarting")
        return httpx.Response(200, json={"stdout": "ok\n", "error": None, "artifacts": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky)) as http:
        executor = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=1
        )
        recovered = await executor.execute("print('ok')", {}, timeout_s=5)
        http.headers["x-scenario"] = "timeout"
        timed_out = await executor.execute("print('ok')", {}, timeout_s=5)

    assert recovered.stdout == "ok\n"
    assert calls["connect"] == 3  # refused twice, then reached
    assert timed_out.error is not None
    assert calls["timeout"] == 1  # the code may have run: never re-sent


async def test_client_does_not_trust_sandbox_artifacts() -> None:
    # A compromised sandbox must not be able to hand the API arbitrary files.
    png = base64.b64encode(b"\x89PNG fake image").decode()
    html = base64.b64encode(b"<script>alert(1)</script>").decode()
    report = {
        "stdout": "",
        "error": None,
        "artifacts": [
            {"filename": "../../etc/passwd.png", "content_type": "image/png", "data_b64": png},
            {"filename": "x.html", "content_type": "text/html", "data_b64": html},
            {"filename": "y.png", "content_type": "image/png", "data_b64": html},
            {"filename": "z.png", "content_type": "image/png", "data_b64": "!!not base64"},
        ],
    }

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=report))
    ) as http:
        executor = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=10, max_artifact_bytes=1000
        )
        result = await executor.execute("x", {}, timeout_s=5)

    assert [(a.filename, a.content_type) for a in result.artifacts] == [("passwd.png", "image/png")]


async def test_interactive_charts_travel_end_to_end(executor: SandboxExecutor) -> None:
    code = (
        "df = pd.DataFrame({'year': [2020, 2021], 'sales': [5, 8]})\n"
        "show_chart(alt.Chart(df).mark_line().encode(x='year:O', y='sales:Q'))"
    )

    result = await executor.execute(code, {}, timeout_s=60)

    assert result.ok, result.error
    [chart] = result.artifacts
    assert chart.filename == "chart_1.vl.json"
    assert chart.content_type.startswith("application/vnd.vegalite.v")
    assert chart.content_type.endswith("+json")
    assert json.loads(chart.data)["mark"]["type"] == "line"


async def test_client_rejects_unsafe_or_malformed_vegalite() -> None:
    def encode(value: object) -> str:
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        return base64.b64encode(raw).decode()

    vegalite = "application/vnd.vegalite.v6+json"
    good = {"mark": "bar", "data": {"values": [{"a": 1}]}}
    report = {
        "stdout": "",
        "error": None,
        "artifacts": [
            {"filename": "../ok.vl.json", "content_type": vegalite, "data_b64": encode(good)},
            {
                "filename": "url.vl.json",
                "content_type": vegalite,
                "data_b64": encode({"mark": "bar", "data": {"url": "http://internal/x"}}),
            },
            {"filename": "list.vl.json", "content_type": vegalite, "data_b64": encode([1])},
            {"filename": "bad.vl.json", "content_type": vegalite, "data_b64": encode(b"{nope")},
            {
                "filename": "type.vl.json",
                "content_type": "application/vnd.vegalite.v6+json; x=y",
                "data_b64": encode(good),
            },
            {"filename": "x.json", "content_type": "application/json", "data_b64": encode(good)},
        ],
    }

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=report))
    ) as http:
        executor = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=10, max_artifact_bytes=1000
        )
        result = await executor.execute("x", {}, timeout_s=5)

    assert [(a.filename, a.content_type) for a in result.artifacts] == [("ok.vl.json", vegalite)]


@pytest.mark.parametrize("slots", [1, 2])
async def test_runs_beyond_the_sandbox_slots_wait_before_sending(slots: int) -> None:
    in_flight = {"now": 0, "most": 0}

    async def slow(_: httpx.Request) -> httpx.Response:
        in_flight["now"] += 1
        in_flight["most"] = max(in_flight["most"], in_flight["now"])
        await anyio.sleep(0.05)
        in_flight["now"] -= 1
        return httpx.Response(200, json={"stdout": "ok\n", "error": None, "artifacts": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as http:
        executor = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=1, slots=slots
        )
        results = []

        async def run() -> None:
            results.append(await executor.execute("print('ok')", {}, timeout_s=5))

        async with anyio.create_task_group() as runs:
            for _ in range(4):
                runs.start_soon(run)

    assert [r.stdout for r in results] == ["ok\n"] * 4
    assert in_flight["most"] == slots  # the rest queued here, not inside the sandbox


async def test_the_sandbox_runs_one_execution_per_slot_at_once(tmp_path: Path) -> None:
    app = create_app(SandboxSettings(token=SecretStr(TOKEN), slots=2, log_json=False))
    signal = (tmp_path / "b-was-here").as_posix()
    waits = f"import os, time\nwhile not os.path.exists({signal!r}): time.sleep(0.1)\nprint('a')"
    signals = f"open({signal!r}, 'w').close()\nprint('b')"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://sandbox") as http:
        executor = SandboxExecutor(
            http, "http://sandbox", TOKEN, max_artifacts=1, max_artifact_bytes=1, slots=2
        )
        results: dict[str, str] = {}

        async def run(name: str, code: str) -> None:
            result = await executor.execute(code, {}, timeout_s=60)
            results[name] = result.stdout.strip() if result.ok else str(result.error)

        async with anyio.create_task_group() as runs:
            runs.start_soon(run, "a", waits)
            await anyio.sleep(0.5)
            runs.start_soon(run, "b", signals)

    assert results == {"a": "a", "b": "b"}  # one slot would leave "a" waiting forever
