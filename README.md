# Bella

Bella is an enterprise-grade data analysis agent served as a FastAPI application. Users upload datasets (CSV, Excel, JSON, Parquet) and ask questions in plain English. A Haystack agent powered by LLMs on NVIDIA NIM explores data, generates and executes pandas code, and answers questions.

Core principle: **no number without code**. Every figure reported in an answer must originate from verifiable code execution on data.

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (v0.13+)
- Docker and Docker Compose

## Quick Start

### 1. Environment Setup

Copy example environment variables:
```bash
cp .env.example .env
```

Install dependencies:
```bash
uv sync --locked
```

### 2. Local Infrastructure (Docker Compose)

Start PostgreSQL, Redis, and local MinIO storage:
```bash
docker compose up -d --build
```

Verify service readiness:
```bash
curl http://localhost:8000/health/ready
```

### 3. Running Migrations

Database migrations are managed via Alembic (async mode):
```bash
uv run alembic upgrade head
```

### 4. Running the Development Server

Start FastAPI with uvicorn factory:
```bash
uv run uvicorn app.main:create_app --factory --reload --port 8000
```

## Testing & Quality

Run code quality checks and tests:
```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy app tests
uv run pytest
```
