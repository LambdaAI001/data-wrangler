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

```bash
docker compose up -d --build
curl http://localhost:8000/health/ready   # database, redis, storage, auth, sandbox: "up"
```

This starts the following services:

| Service | Address |
|---|---|
| API | <http://localhost:8000> (docs at `/docs`) |
| Keycloak (login) | <http://localhost:8080>, admin console user `admin` / `admin` |
| MinIO console | <http://localhost:9001> |
| Grafana (traces, metrics, logs) | <http://localhost:3000>, dashboard "Bella" |
| Worker | Processes uploads and answers questions; no port |
| Code sandbox | Internal only; reachable from workers alone |

It also runs Postgres, Redis and the migrations. Add workers with
`docker compose up -d --scale worker=3`.

### Sign in and try it

The local Keycloak realm `bella` has two users: `alice` / `alice` and `bob` / `bob`.
Each user's first request creates their account and a personal workspace.

```bash
TOKEN=$(curl -s -d "client_id=bella-cli&grant_type=password&username=alice&password=alice" \
  http://localhost:8080/realms/bella/protocol/openid-connect/token | jq -r .access_token)
AUTH="Authorization: Bearer $TOKEN"

curl -H "$AUTH" http://localhost:8000/api/v1/me
curl -H "$AUTH" -F "file=@sales.csv;type=text/csv" http://localhost:8000/api/v1/datasets
curl -H "$AUTH" -H "content-type: application/json" -d '{}' \
  http://localhost:8000/api/v1/conversations
curl -N -H "$AUTH" -H "content-type: application/json" \
  -d '{"content": "Which region grew fastest?"}' \
  http://localhost:8000/api/v1/conversations/<conversation-id>/messages
```

Notes on these requests:
- **Uploads are processed in the background.** The upload returns `202` with the dataset
  in status `processing`; poll `GET /api/v1/datasets/<id>` until it is `ready` (or
  `failed`, with a reason). Files up to 1 GB are accepted (Excel up to 200 MB).
- **Picking a workspace.** Users who belong to more than one workspace must send
  `X-Workspace-ID: <id>`; `/me` lists their workspaces.
- **Streamed answers.** The question endpoint streams Server-Sent Events: `message_start`,
  `tool_call` (with the code), `tool_result`, `artifact` (charts, fetched from
  `/api/v1/artifacts/<id>`), then `answer` or `error`, then `done`. A client that loses
  the stream can replay it from
  `GET /api/v1/conversations/<id>/messages/<user-message-id>/events` for an hour.

The `bella-cli` client uses Keycloak's password grant. It exists for local testing only;
browsers use `bella-web`, which signs in with the authorization code flow and PKCE.

### Running the API outside Docker

```bash
docker compose up -d postgres redis minio keycloak
uv run alembic upgrade head
uv run uvicorn app.main:create_app --factory --reload --port 8000
uv run python -m app.worker            # in a second terminal
```

Outside Docker, code runs in a local subprocess (`BELLA_EXECUTOR_BACKEND=subprocess`). That
is **not** a security boundary; use it only for development.

## Test

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy app tests
uv run pytest                          # unit tests: no services, no network
uv run pytest -m integration           # needs: docker compose up -d postgres redis minio
docker compose exec -T worker python - < scripts/check_sandbox.py   # attacks the sandbox
```

End-to-end smoke test (calls the real NVIDIA API and spends tokens): set
`BELLA_NVIDIA_API_KEY` and `BELLA_E2E_BALANCE_SHEET_CSV` (path to the Stats NZ file
`annual-balance-sheets-2007-2025-provisional.csv`), then run `uv run pytest -m e2e`.

### Evaluation suite

`tests/evals` asks the real model ten questions with known answers over small datasets
that each hide a trap. The traps are totals rows, suppressed values, Latin-1 text, a
specific Excel sheet, a missing currency, a dataset only reachable through `sql()`, and
a question the data can't answer. Answers are scored automatically: every expected number
must appear (in any reasonable format), required and forbidden phrases are checked, and
the answer must be verified by code.

```bash
BELLA_NVIDIA_API_KEY=... uv run python -m tests.evals.run          # all cases
uv run python -m tests.evals.run --case latin1-city-names           # one case
```

It needs no services and writes `evals-report/report.{md,json}`. The suite passes at an
80% pass rate (`--min-pass-rate`), since model answers vary. In CI it runs weekly and on
demand (the `Evals` workflow), using the repository secret `NVIDIA_API_KEY`.

## Architecture

```
app/
  api/            thin FastAPI routes, dependencies (auth, permissions, rate limits), SSE
  auth/           token verification (JWKS), workspace context, role permissions
  services/       business logic: datasets, ingestion, conversations, turns, workspaces,
                  identity, audit, artifacts
  repositories/   all SQL; every query is scoped to a workspace
  agent/          Haystack Agent, tools, prompts, LLM factory (primary + fallback model)
  executor/       CodeExecutor interface; subprocess (dev) and sandbox client
  sandbox/        the sandbox service's server
  jobs/           Postgres job queue and the worker loop (entry point: app/worker.py)
  db/             SQLAlchemy models and session; migrations live in migrations/
  infra/          object storage (S3 API via aioboto3), Redis, rate limiter, turn event
                  streams, Parquet cache
  core/           settings, logging, middleware (request context, body limits), errors
```

- **Authentication.** Every `/api/v1` route needs a bearer token from Keycloak. Tokens are
  verified against Keycloak's published keys, checking issuer, audience and expiry.
  Keycloak owns identity; Bella keeps users, workspaces and memberships.
- **Workspaces and roles.** A user can belong to several workspaces, each with a role:
  - **Viewer:** reads datasets and asks questions.
  - **Member:** also uploads and deletes datasets.
  - **Admin:** also manages members, sees every conversation and reads the audit log.
  - **Owner:** also manages admins and other owners.

  Datasets are shared across the workspace. Conversations and their charts are private to
  their creator, except that admins and owners can read them.
- **Background jobs.** Uploads and answers run in worker processes. Jobs live in a
  Postgres table, are created in the same transaction as the change that needs them, and
  are claimed with `SELECT … FOR UPDATE SKIP LOCKED`. Leases and heartbeats recover jobs
  from workers that die; failures retry with backoff.
- **Datasets.** Uploads are checked (size, extension, file content, zip-bomb guard) and
  stored; a worker then converts them to Parquet, with DuckDB for CSV, JSON and Parquet
  (streaming, memory-capped) and pandas for Excel. Each Excel sheet becomes its own
  dataset. Each dataset gets a profile that feeds `describe_dataset`. Only empty cells
  count as missing, so codes such as `..` reach the agent unchanged.
- **Agent turns.** Posting a message saves it and queues the answer. A worker runs the
  agent and publishes its events to a Redis stream, which the API relays as SSE. The
  answer is saved even if the client disconnects. A worker that dies mid-answer leaves
  the turn marked as interrupted.
- **Large datasets.** In the agent's code, `sql(query)` runs DuckDB SQL over the datasets.
  Datasets too large to load as DataFrames are reachable through `sql()` only.
- **Resilience.** Storage calls retry transient failures; the sandbox client retries only
  when its request never arrived, so code never runs twice. Workers cache dataset files
  on disk. Charts are served as immutable, so browsers cache them.
- **Code sandbox.** Agent code runs in a separate container:
  - internal-only network (no internet, databases or storage)
  - read-only filesystem
  - a separate unprivileged account that can't read the server's secrets
  - one run at a time, with every process and file purged afterwards

  `scripts/check_sandbox.py` verifies these properties against the real container.
- **Audit log.** Changes to datasets, conversations, workspaces and memberships, plus
  first logins, are recorded in the same transaction as the change. Each event records the
  actor, request ID, IP address and user agent, but never message content.
- **Limits.** There are per-user rate limits in Redis (requests, questions and uploads; a
  429 includes `Retry-After`). Request bodies are size-limited before they're parsed.
- **Usage and budgets.** Each answer records its tokens and an estimated cost, from
  per-model prices in `BELLA_LLM_PRICES`; models with no price show no cost rather than a
  guessed one. Owners can set a workspace's monthly token budget with
  `PATCH /workspaces/{id}`. Once it's used up, new questions get `429 budget_exceeded`
  until the month ends. Admins see usage by day, user or model at
  `GET /workspaces/{id}/usage`.
- **Observability.** With `BELLA_OTEL_ENABLED`, the API and workers send OpenTelemetry
  traces and metrics over OTLP. One trace follows a question from the API request through
  the worker, the agent's LLM calls and tools, and the sandbox. Log lines carry the trace
  ID. Spans never include prompts, code or data values, and SQL is recorded with
  placeholders. Locally, Grafana shows it all, including a "Bella" dashboard with answers,
  latency, tokens, cost, tools, jobs, queue wait and refusals.
- **Errors.** Every error uses one envelope:
  `{"error": {"code", "message", "details", "request_id"}}`.
- **Third-party telemetry.** Haystack's own usage telemetry to its vendor is disabled.

Configuration is via `BELLA_*` environment variables; see `app/core/config.py` and
`.env.example`.
