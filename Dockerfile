# syntax=docker/dockerfile:1

FROM python:3.12.16-slim-trixie AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: this layer stays cached until the lockfile changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

FROM python:3.12.16-slim-trixie AS runtime
# bella runs the API. sandbox-runner-1..8 are the accounts the sandbox service runs agent
# code as, one per parallel slot and one per open session (BELLA_SANDBOX_SLOTS + _SESSIONS,
# at most 8), each with its own group so runs cannot read each other's files (the same
# image serves both; see docker-compose.yml).
RUN groupadd --system bella && useradd --system --gid bella --no-create-home bella && \
    for n in 1 2 3 4 5 6 7 8; do \
      groupadd --system "sandbox-$n" && \
      useradd --system --gid "sandbox-$n" --no-create-home --shell /usr/sbin/nologin \
        "sandbox-runner-$n"; \
    done && \
    mkdir -p /scratch && chmod 0755 /scratch
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    HAYSTACK_TELEMETRY_ENABLED=False \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=builder /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
USER bella
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]