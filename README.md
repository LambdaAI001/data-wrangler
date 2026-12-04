# Bella

Bella is a data analysis agent served as a FastAPI application. Users upload datasets
(CSV, Excel, JSON, Parquet) and ask questions in plain English. A Haystack agent, powered
by a language model (NVIDIA NIM, OpenAI, Azure OpenAI, Gemini or Anthropic), explores the data, writes and runs pandas code, fixes its own
errors, creates charts, and answers in markdown.

Core principle: **no number without code**. Every figure in an answer must come from code
that actually ran on the data. If the model answers without running code, it is sent back
once to verify its answer with the code tool.

## Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.13+
- Docker with Docker Compose
- An API key for at least one model provider (only needed to ask questions): NVIDIA NIM,
  OpenAI, Azure OpenAI, Google Gemini or Anthropic
- Node.js 26 (only to work on the web app outside Docker)

## Setup

```bash
cp .env.example .env          # then set a provider and its key (see "Language models")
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
| Web app | <http://localhost:5173> |
| API | <http://localhost:8000> (docs at `/docs`) |
| Keycloak (login) | <http://localhost:8080>, admin console user `admin` / `admin` |
| MinIO console | <http://localhost:9001> |
| Worker | Processes uploads and answers questions; no port |
| Code sandbox | Internal only; reachable from workers alone |

Grafana (traces, metrics, logs) is opt-in: set `BELLA_OTEL_ENABLED=true` in `.env` and run
`docker compose --profile observability up -d`. It opens at <http://localhost:3001>
(dashboard "Bella"; `BELLA_GRAFANA_PORT` changes the port).

It also runs Postgres, Redis and the migrations. Add workers with
`docker compose up -d --scale worker=3`.

### Sign in and try it

Open <http://localhost:5173> and sign in. The local Keycloak realm `bella` has three
users: `alice` / `alice`, `bob` / `bob`, and `ops` / `ops`, a platform administrator.
Each user's first sign-in creates their account and a personal workspace.

The web app covers chat (with live tool calls, charts and export), datasets (upload,
import from a database, profiles), database connections, workspace settings (members,
usage and budget, audit log) and, for platform administrators, every workspace and user.

To call the API directly:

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
  `/api/v1/artifacts/<id>`), then `answer` or `error`, then `done`. The answer text
  streams as it is written: `answer_delta` events add text to a draft, and
  `answer_reset` clears the draft when it turns out not to be the answer (the model went
  on to run code, the answer was sent back for verification, or the fallback model took
  over). The final `answer` event is authoritative. A client that loses the stream can
  replay it, deltas included, from
  `GET /api/v1/conversations/<id>/messages/<user-message-id>/events` for an hour.

The `bella-cli` client uses Keycloak's password grant. It exists for local testing only;
browsers use `bella-web`, which signs in with the authorization code flow and PKCE.

### Database connections

Workspace admins and owners can save connections to PostgreSQL, MySQL or SQL Server
(`/api/v1/connections`). Members then import a query's result as a dataset
(`POST /api/v1/datasets/import` with `connection_id`, `name` and `query`) and refresh it
later (`POST /api/v1/datasets/{id}/refresh`). The agent never queries customer databases
itself; it works on the imported copy.

- **Setup.** Set `BELLA_SECRETS_KEYS` (see `.env.example`); passwords are stored encrypted
  with it and never returned by the API.
- **Read only.** Only a single `SELECT` (or `WITH … SELECT`) is accepted. Imports run in
  read-only transactions on PostgreSQL and MySQL. SQL Server has no such mode, so use an
  account with read-only rights there (good practice for every database).
- **Network.** Connections may reach public addresses only; private, loopback and
  link-local addresses are refused unless listed in `BELLA_CONNECTION_ALLOWED_HOSTS` or
  `BELLA_CONNECTION_ALLOWED_NETWORKS`. The address is checked after DNS resolution.
- **Local test databases.** `docker compose --profile connectors up -d mysql sqlserver`
  starts MySQL (`root` / `bella-test`, database `customer_test`) and SQL Server
  (`sa` / `Bella-test-1`). Allow them with
  `BELLA_CONNECTION_ALLOWED_HOSTS=["mysql", "sqlserver"]`.

### Language models

Bella runs on any of five providers, chosen per job in `.env` (see `.env.example`):
`nvidia`, `openai`, `azure_openai`, `gemini` and `anthropic`.

- **Jobs:** the main job answers questions (`BELLA_LLM_PROVIDER`, `BELLA_LLM_MODEL`); the
  fallback takes over when it fails, on any provider (`BELLA_LLM_FALLBACK_PROVIDER`,
  `BELLA_LLM_FALLBACK_MODEL`); follow-up suggestions and deep analysis default to the
  main job (`BELLA_LLM_FOLLOW_UPS_*`, `BELLA_LLM_DEEP_*`).
- **Deep analysis** (the Quick/Deep switch in the composer; `mode: "deep"` on
  `POST .../messages`): Bella first drafts an analysis plan, works through it with more
  steps (`BELLA_AGENT_DEEP_MAX_STEPS`) and time (`BELLA_AGENT_DEEP_RUN_TIMEOUT_S`), then
  reviews its draft against the code output (numbers, data issues, method, uncertainty)
  and fixes what the review finds, once. The plan and the review stream as `plan` and
  `review` events and are saved with the answer (`analysis`). It uses roughly twice the
  tokens of a quick answer.
- **Workspace glossary** (the Glossary page; `/api/v1/glossary`) and **column
  descriptions** (on a dataset's page; `PUT /api/v1/datasets/{id}/column-notes`): how the
  organisation defines its terms and what columns mean. Members, admins and owners edit
  them, everyone reads them, and every change is audited (without the text). Bella
  receives the glossary with each question, terms the question uses first, up to
  `BELLA_AGENT_GLOSSARY_MAX_CHARS`; it applies a definition and says so in its answer.
  Column descriptions come with `describe_dataset`. Both travel in messages the privacy
  guard masks, never in the system prompt. A workspace holds up to
  `BELLA_GLOSSARY_MAX_TERMS` terms.
- **Credentials** are per provider: `BELLA_NVIDIA_API_KEY`, `BELLA_OPENAI_API_KEY`,
  `BELLA_AZURE_OPENAI_API_KEY` with `BELLA_AZURE_OPENAI_ENDPOINT` (models are deployment
  names), `BELLA_GEMINI_API_KEY`, `BELLA_ANTHROPIC_API_KEY`. A job you set whose provider
  has no credentials stops the app at start-up, naming the missing variables.
- **One behaviour everywhere:** generation settings are translated per provider (Gemini's
  `max_output_tokens`, OpenAI's `max_completion_tokens`), token usage is read the same
  way for budgets and costs, and privacy masking applies to every provider.

### Personal data protection

Everything sent to the language model is masked first with
[Presidio](https://presidio.dataprivacystack.org/) (spaCy `en_core_web_lg`), on Bella's own
servers (`app/privacy/`). The model sees placeholders such as `<PERSON_1>`; Bella restores
real values in its code and answers, so the provider never receives them.

- **Masked:** names, emails, phone numbers, card numbers, bank accounts (IBAN), IP
  addresses, Kenyan national ID numbers, KRA PINs, passport, policy and claim numbers.
  **Not masked:** dates, locations, amounts and nationality (needed for analysis).
  `GET /api/v1/privacy` serves this list; the web app shows it from there.
- **How:** a wrapper around the agent's chat generator masks every message (questions,
  history, tool calls and results) and unmasks replies. An upload-time scan marks
  personal-data columns, whose values are then masked exactly. If masking fails, nothing
  is sent (the answer fails with `privacy_unavailable`).
- **Evidence:** each answer stores counts by type (never values) and each tool output as
  the model saw it; a `privacy.masked` audit event is written per answer, and
  `GET /api/v1/privacy/stats` totals them for workspace admins.
- **Settings:** `BELLA_PRIVACY_ENABLED` (default on), `BELLA_PRIVACY_SPACY_MODEL`,
  `BELLA_PRIVACY_SCORE_THRESHOLD`. The model adds about 0.7 GB to the image and about
  0.5 GB to each worker's memory.

### Export and administration

- **Export.** `GET /api/v1/conversations/{id}/export?format=html|docx` downloads a
  conversation as a self-contained HTML page or a Word document, with its charts and, in an
  appendix, the code behind each answer and its output.
- **Platform administration.** Users with the Keycloak realm role `bella-admin`
  (`BELLA_AUTH_PLATFORM_ADMIN_ROLE`) can use `/api/v1/admin`: every workspace and user,
  platform usage, and any workspace's token budget. Grant the role in Keycloak.

### Running the API outside Docker

```bash
docker compose up -d postgres redis minio keycloak
uv run alembic upgrade head
uv run uvicorn app.main:create_app --factory --reload --port 8000
uv run python -m app.worker            # in a second terminal
```

For the web app with hot reload (it uses the same port, so stop the `web` container first):

```bash
docker compose stop web
cd web && npm ci && npm run dev        # http://localhost:5173
```

It reads `VITE_API_URL`, `VITE_OIDC_AUTHORITY`, `VITE_OIDC_CLIENT_ID` and
`VITE_PLATFORM_ADMIN_ROLE` (defaults suit the local stack). In the Docker image they are
build arguments, since Vite builds them into the bundle.

Outside Docker, code runs in a local subprocess (`BELLA_EXECUTOR_BACKEND=subprocess`). That
is **not** a security boundary; use it only for development.

## Test

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy app tests
uv run pytest                          # unit tests: no services, no network
uv run pytest -m integration           # needs: docker compose up -d postgres redis minio
docker compose exec -T worker python - < scripts/check_sandbox.py   # attacks the sandbox
cd web && npm run typecheck && npm test && npm run build           # web app
```

Live connector tests (`tests/integration/test_connectors_live.py`) also need the
`connectors` compose profile running; they are skipped when its databases are down.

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
uv run python -m tests.evals.run          # all cases (uses the configured provider)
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
  agent/          Haystack Agent, tools, prompts; llm/ builds each job's model per provider
  executor/       CodeExecutor interface; subprocess (dev) and sandbox client
  sandbox/        the sandbox service's server
  jobs/           Postgres job queue and the worker loop (entry point: app/worker.py)
  db/             SQLAlchemy models and session; migrations live in migrations/
  infra/          object storage (S3 API via aioboto3), Redis, rate limiter, turn event
                  streams, Parquet cache
  connectors/     customer databases: drivers, query validation, egress guard,
                  credential encryption, Parquet writer
  core/           settings, logging, middleware (request context, body limits), errors
web/              React + TypeScript single-page app (Vite), served by nginx in Docker
```

- **Authentication.** Every `/api/v1` route needs a bearer token from Keycloak. Tokens are
  verified against Keycloak's published keys, checking issuer, audience and expiry.
  Keycloak owns identity; Bella keeps users, workspaces and memberships.
- **Workspaces and roles.** A user can belong to several workspaces, each with a role:
  - **Viewer:** reads datasets and asks questions.
  - **Member:** also uploads, imports and deletes datasets.
  - **Admin:** also manages members and database connections, sees every conversation,
    and reads the audit log and usage.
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
- **Web app.** A static React app that signs in to Keycloak (`bella-web`, code flow with
  PKCE; tokens kept in session storage and renewed silently) and calls the API with CORS.
  It reads answer streams with `fetch`, since `EventSource` can't send a token. Answers
  are rendered as markdown with raw HTML disabled.
- **Errors.** Every error uses one envelope:
  `{"error": {"code", "message", "details", "request_id"}}`.
- **Third-party telemetry.** Haystack's own usage telemetry to its vendor is disabled.

Configuration is via `BELLA_*` environment variables; see `app/core/config.py` and
`.env.example`.
