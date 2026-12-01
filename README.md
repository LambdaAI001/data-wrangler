# Bella

Bella is a data analysis agent served as a FastAPI application. Users upload datasets
(CSV, Excel, JSON, Parquet) and ask questions in plain English. A Haystack agent, powered
by an LLM on NVIDIA NIM, explores the data, writes and runs pandas code, fixes its own
errors, creates charts, and answers in markdown.

Core principle: **no number without code**. Every figure in an answer must come from code
that actually ran on the data. If the model answers without running code, it is sent back
once to verify its answer with the code tool.

## Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.13+
- Docker with Docker Compose
- An NVIDIA NIM API key (only needed to ask questions)

## Setup

```bash
cp .env.example .env          # then set BELLA_NVIDIA_API_KEY
uv sync --locked
```

## Run

Everything in Docker (Postgres, Redis, MinIO, migrations + dev seed, API):

```bash
docker compose up -d --build
curl http://localhost:8000/health/ready   # database, redis and storage should be "up"
```

API docs: <http://localhost:8000/docs>. MinIO console: <http://localhost:9001>.

Or run the API locally against the compose services:

```bash
docker compose up -d postgres redis minio
uv run alembic upgrade head
uv run python -m app.seed                 # creates the development workspace
uv run uvicorn app.main:create_app --factory --reload --port 8000
```

### Try it

```bash
curl -F "file=@sales.csv;type=text/csv" http://localhost:8000/api/v1/datasets
curl -H "content-type: application/json" -d '{}' http://localhost:8000/api/v1/conversations
curl -N -H "content-type: application/json" -d '{"content": "Which region grew fastest?"}' \
  http://localhost:8000/api/v1/conversations/<conversation-id>/messages
```

The last call streams Server-Sent Events: `message_start`, `tool_call` (with the code),
`tool_result`, `artifact` (charts, fetched from `/api/v1/artifacts/<id>`), then `answer` or
`error`, then `done`.

## Test

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy app tests
uv run pytest                          # unit tests: no services, no network
uv run pytest -m integration           # needs: docker compose up -d postgres minio
```

End-to-end smoke test (calls the real NVIDIA API and spends tokens): set
`BELLA_NVIDIA_API_KEY` and `BELLA_E2E_BALANCE_SHEET_CSV` (path to the Stats NZ file
`annual-balance-sheets-2007-2025-provisional.csv`), then run `uv run pytest -m e2e`.

## Architecture

```
app/
  api/            thin FastAPI routes, dependencies, SSE encoding
  services/       business logic: datasets, ingestion, conversations, turns, artifacts
  repositories/   all SQL; every query is scoped to a workspace
  agent/          Haystack Agent, tools, prompts, LLM factory (primary + fallback model)
  executor/       CodeExecutor interface + subprocess implementation
  db/             SQLAlchemy models and session; migrations live in migrations/
  infra/          object storage (S3 API via aioboto3) and Redis clients
  core/           settings, logging, request-context middleware, error envelope
```

- **Datasets.** Uploads are streamed to object storage and converted to Parquet in a
  worker thread. Each Excel sheet becomes its own dataset. A stored profile (dtypes, null
  and unique counts, samples, numeric summary, and non-numeric codes such as `..` found in
  mostly-numeric columns) feeds `describe_dataset`. Only empty cells are treated as missing,
  so codes reach the agent unchanged.
- **Agent turns.** `POST .../messages` saves the user's message, then runs the agent in an
  app-level background task group. The run continues and is saved if the client
  disconnects. Tool calls, truncated results, model, token usage and latency are stored on
  the assistant message. Charts are stored as artifacts as soon as they are produced.
- **Code execution.** `run_python` runs in a separate `python -I` process with a hard
  timeout, memory and CPU limits (POSIX), capped output and no secrets in its environment.
  **This is not a security boundary**; Phase 2 replaces it with a container sandbox behind
  the same `CodeExecutor` interface.
- **Tenancy.** Every tenant-owned table has `workspace_id`. Until authentication arrives
  (Phase 2), all requests use a seeded development workspace via the single
  `get_current_workspace` dependency, which refuses to run in production.
- **Errors.** Every error uses one envelope:
  `{"error": {"code", "message", "details", "request_id"}}`.
- **Telemetry.** Haystack's third-party usage telemetry is disabled.

Configuration is via `BELLA_*` environment variables; see `app/core/config.py` and
`.env.example`.
