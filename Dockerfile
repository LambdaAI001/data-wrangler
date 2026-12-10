# syntax=docker/dockerfile:1

# One Dockerfile, one image per service, each with only what that service runs:
#   api      the API and migrations: no models, no analysis libraries for agent code
#   worker   dataset processing and answers: the privacy models (spaCy, the name model)
#   sandbox  runs agent code: its server and the analysis libraries, nothing else
# Build one with --target (docker compose picks the right one for each service).

# The multilingual name model (BELLA_PRIVACY_NAME_MODEL, see app/privacy/names.py), from a
# pinned revision, exported to 8-bit ONNX at build time: workers never download it, and
# need no torch. Build with --build-arg NAME_MODEL= for a worker without it (names are
# then found by spaCy alone).
ARG NAME_MODEL=masakhane/afroxlmr-large-ner-masakhaner-1.0_2.0
ARG NAME_MODEL_REVISION=d15d8ba541b2ddf439dc116b50c8a5fa8ace2c48
ARG PYTHON=python:3.12.16-slim-trixie

FROM ${PYTHON} AS uv
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: these layers stay cached until the lockfile changes.
COPY pyproject.toml uv.lock ./

FROM uv AS api-deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

FROM uv AS worker-deps
ARG NAME_MODEL
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra privacy-models ${NAME_MODEL:+--extra names}

FROM uv AS sandbox-deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --only-group sandbox

# torch and transformers live only here, to export the model; none of it is shipped.
FROM uv AS name-model
ARG NAME_MODEL
ARG NAME_MODEL_REVISION
COPY scripts/export_name_model.py ./
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=cache,target=/root/.cache/huggingface \
    mkdir -p /models && if [ -n "$NAME_MODEL" ]; then \
      uv sync --locked --only-group name-export && \
      .venv/bin/python export_name_model.py "$NAME_MODEL" "$NAME_MODEL_REVISION" /models/names; \
    fi

FROM ${PYTHON} AS base
RUN groupadd --system bella && useradd --system --gid bella --no-create-home bella
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    HAYSTACK_TELEMETRY_ENABLED=False \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

FROM base AS sandbox
# sandbox-runner-1..8 are the accounts agent code runs as, one per parallel slot and one
# per open session (BELLA_SANDBOX_SLOTS + _SESSIONS, at most 8), each with its own group
# so runs cannot read each other's files (see docker-compose.yml).
RUN for n in 1 2 3 4 5 6 7 8; do \
      groupadd --system "sandbox-$n" && \
      useradd --system --gid "sandbox-$n" --no-create-home --shell /usr/sbin/nologin \
        "sandbox-runner-$n"; \
    done && \
    mkdir -p /scratch && chmod 0755 /scratch
COPY --from=sandbox-deps /app/.venv /app/.venv
COPY app ./app
USER bella
EXPOSE 8090
CMD ["uvicorn", "app.sandbox.server:create_app", "--factory", "--host", "0.0.0.0", "--port", "8090", "--no-access-log"]

FROM base AS worker
ARG NAME_MODEL
ENV BELLA_PRIVACY_NAME_MODEL=${NAME_MODEL:+/app/models/names}
COPY --from=worker-deps /app/.venv /app/.venv
COPY --from=name-model /models /app/models
COPY app ./app
USER bella
CMD ["python", "-m", "app.worker"]

# Last, so a plain `docker build .` builds the API.
FROM base AS api
COPY --from=api-deps /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
USER bella
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
