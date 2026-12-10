# Bella

Bella is a data analysis agent served as a FastAPI application. Users upload datasets
(CSV, Excel, JSON, Parquet) and ask questions in plain English. A Haystack agent, powered
by a language model (NVIDIA NIM, OpenAI, Azure OpenAI, Gemini or Anthropic), explores the data, writes and runs pandas code, fixes its own
errors, creates charts, and answers in markdown.

Core principle: **no number without code**. Every figure in an answer must come from code
that actually ran on the data (or from the question and conversation). Each figure is
traced to the tool output it came from, allowing for rounding, percentages and scales
(1.2M); an answer with figures found nowhere is sent back once to compute them, and any
still unsupported are recorded with the answer (`BELLA_AGENT_FIGURE_CHECK`).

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
  and fixes what the review finds, once. The reviewer is also told which figures in the
  draft no output supports, and it can be a different model (`BELLA_LLM_REVIEW_*`; a
  different model family gives a more independent review). The plan and the review
  stream as `plan` and `review` events and are saved with the answer (`analysis`, with
  the reviewer's model and the automated findings). It uses roughly twice the tokens of
  a quick answer.
- **Clarifying questions:** when a question could be read in ways that change the
  answer and nothing settles it, Bella asks instead of guessing (the `ask_user` tool). The
  question ends the turn and comes with options the user can pick with one click (saved
  as `clarification` on the message; no figure check, review or suggestions apply).
- **Saved tables:** when Bella builds a table worth coming back to (cleaned, joined or
  reshaped data), its code keeps it with `save_table(df, name, description)`. Later
  questions in the conversation load it as `df_<name>` instead of repeating the work.
  A saved table is treated like an upload: it's read and rewritten, profiled, and scanned
  for personal data by column name, by value (Presidio) and by lineage (a column holding
  a personal-data column's values keeps its type, whatever it's now called). It belongs
  to its conversation and is deleted with it, and with any dataset it was computed from.
  Each run saves up to `BELLA_EXECUTOR_MAX_TABLES` tables of at most
  `BELLA_EXECUTOR_MAX_TABLE_BYTES`; a conversation keeps up to
  `BELLA_AGENT_SAVED_TABLES_MAX` (0 turns saving off). They stream as `table_saved`
  events; `GET /api/v1/conversations/{id}/tables` lists them and the conversation's
  creator can delete one.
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
- **Prompt caching** (`BELLA_LLM_PROMPT_CACHING`, on by default): each step of an answer
  re-sends the previous step's prompt plus a little more, and providers serve that prefix
  from cache. Anthropic gets automatic caching (`cache_control`;
  `BELLA_LLM_ANTHROPIC_CACHE_TTL` sets 5m or 1h), OpenAI and Azure OpenAI a per-conversation
  `prompt_cache_key`, and Gemini and NVIDIA's hosted API cache prefixes on their own.
  Answers record their cached tokens (`cached_prompt_tokens`), the usage report totals
  them, and `BELLA_LLM_PRICES` can price them (`cached_input_per_million`,
  `cache_write_per_million`).
- **Context budget** (`BELLA_AGENT_CONTEXT_HIGH_TOKENS` / `_LOW_TOKENS`): in a long answer,
  once the prompt passes the high mark, the oldest tool outputs are shortened down to the
  low mark in one jump. Those outputs then stay shortened the same way, so the cached
  prefix stays valid until the next jump. The model sees less; the stored trace and the
  figure check keep the full outputs.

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
- **Names in Swahili and Sheng:** a multilingual model
  (`masakhane/afroxlmr-large-ner-masakhaner-1.0_2.0`) runs next to spaCy on every text and
  what either finds is masked; it finds 87% of name characters in our test sentences
  against spaCy's 64% (`scripts/eval_name_detection.py`). The worker image builds it in,
  exported to 8-bit ONNX (`scripts/export_name_model.py`): about 0.6 GB on disk and in
  memory, run by onnxruntime without torch. Build with `--build-arg NAME_MODEL=` to leave it
  out. Outside Docker, export it once and set `BELLA_PRIVACY_NAME_MODEL` to the directory.
- **Small groups:** figures computed from fewer than 5 rows of data about people (datasets
  with personal-data columns) are hidden from the model, in pandas and in `sql()`, and it
  is told to report them as too few to show. Workspace owners can change the minimum in
  Settings → Privacy (0 turns it off). A safeguard against accidental disclosure, not a
  security boundary: see `docs/plans/agent-reliability.md` (phase 10) for its limits.
- **Settings:** `BELLA_PRIVACY_ENABLED` (default on), `BELLA_PRIVACY_SPACY_MODEL`,
  `BELLA_PRIVACY_SCORE_THRESHOLD`, `BELLA_PRIVACY_NAME_MODEL`,
  `BELLA_PRIVACY_MIN_GROUP_SIZE` (default 5). spaCy adds about 0.4 GB to the worker image
  and about 0.5 GB to each worker's memory.

### Images

One `Dockerfile` builds a separate image per service, each with only what it runs
(`docker compose` picks the target): `api` (also runs migrations; no models, no analysis
libraries), `worker` (the privacy models) and `sandbox` (its server and the libraries agent
code uses; no models or LLM clients). The sandbox's packages are the
`sandbox` dependency group in `pyproject.toml`: add a library there for agent code to use.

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

`tests/evals` asks the real model questions with known answers over small datasets that
each hide a trap (`tests/evals/cases.py` and the business domains in `tests/evals/domains`). The traps are totals rows, suppressed values, Latin-1 text, a
specific Excel sheet, a missing currency, a dataset only reachable through `sql()`, and
a question the data can't answer. Answers are scored automatically: every expected number
must appear (in any reasonable format), required and forbidden phrases are checked, and
the answer must be verified by code.

```bash
uv run python -m tests.evals.run          # all cases (uses the configured provider)
uv run python -m tests.evals.run --case latin1-city-names           # one case
uv run python -m tests.evals.run --suite smoke                      # the PR subset
```

It needs no services and writes `evals-report/report.{md,json}`. Besides pass rates, the
report shows what the answers cost: the share of prompt tokens served from cache, the
steps taken and how many failed, the answers sent back for unsourced figures, and the
cost when `BELLA_LLM_PRICES` prices the model. The suite passes at an 80% pass rate
(`--min-pass-rate`), since model answers vary. In CI (the `Evals` workflow, using the
repository secret `NVIDIA_API_KEY`), the full suite runs weekly and on demand. The smoke
suite runs on pull requests that change the agent, the executor, privacy or the sandbox.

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
  answer is saved even if the client disconnects. Answers are checkpointed after every
  step (`BELLA_AGENT_RESUME`, on by default). If a worker stops mid-answer (a deploy, a
  crash), another worker carries on from the last step: it re-runs the code that had
  succeeded to rebuild the Python session, then continues, and the stream says so with
  a `note`. A turn is marked as interrupted only once that second attempt is also lost.
- **Large datasets.** In the agent's code, `sql(query)` runs DuckDB SQL over the datasets.
  Datasets too large to load as DataFrames are reachable through `sql()` only.
- **Resilience.** Storage calls retry transient failures; the sandbox client retries only
  when its request never arrived, so code never runs twice. Workers cache dataset files
  on disk. Charts are served as immutable, so browsers cache them.
- **Code sandbox.** Agent code runs in a separate container:
  - internal-only network (no internet, databases or storage)
  - read-only filesystem
  - a separate unprivileged account that can't read the server's secrets
  - each account serves one answer at a time, and every process and file is purged before
    it serves another
- **Python sessions.** The runs of one answer share a Python process, so variables persist
  from one `run_python` call to the next and each dataset is uploaded and loaded once. If a
  run times out or crashes, the next one starts a fresh process, reloads the datasets and
  tells the model its variables are gone. If no session is free within
  `BELLA_SANDBOX_SESSION_WAIT_S`, the answer runs each piece of code afresh instead.
  Sessions that go unused are ended. `BELLA_EXECUTOR_SESSIONS=false` turns sessions off.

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
