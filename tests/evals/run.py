"""Run the evaluation suite against the real LLM. Spends tokens.

    uv run python -m tests.evals.run [--case ID ...] [--out DIR]

Uses the real agent, ingestion and code executor, with in-memory storage: no database
or other services are needed. Writes ``report.json`` and ``report.md`` to ``--out`` and
exits non-zero when the pass rate is below ``--min-pass-rate`` (LLM answers vary, so the
bar is a rate, not every case).
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import anyio
from pydantic import SecretStr

from app.agent.events import AgentEvent
from app.agent.llm import build_chat_generator
from app.agent.service import AgentService, AgentUnavailableError
from app.core.config import Settings
from app.db.models import Artifact, Dataset, DatasetStatus
from app.executor import ArtifactFile
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.privacy.detector import build_detector
from app.services.ingestion import format_of, prepare_tables
from app.services.usage import estimate_cost
from tests.evals.cases import CASES, EvalCase
from tests.evals.scoring import score
from tests.fakes import FakeStorage

DATA = Path(__file__).with_name("data")


@dataclass
class CaseResult:
    id: str
    passed: bool
    problems: list[str]
    latency_s: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None
    model: str | None
    answer: str


def eval_settings() -> Settings:
    """Real LLM settings from the environment; placeholders for services the run never uses."""
    return Settings(
        _env_file=None,
        database_url=SecretStr("postgresql+asyncpg://unused:unused@localhost/unused"),
        redis_url=SecretStr("redis://localhost:6379/0"),
        storage_access_key=SecretStr("unused"),
        storage_secret_key=SecretStr("unused"),
    )


def load_datasets(names: tuple[str, ...], storage: FakeStorage, workdir: Path) -> list[Dataset]:
    datasets = []
    for name in names:
        source = DATA / name
        out = workdir / uuid.uuid4().hex
        out.mkdir()
        tables = prepare_tables(source, format_of(name), out, sample_rows=5)
        for table in tables:
            key = f"eval/{uuid.uuid4().hex}.parquet"
            storage.objects[key] = table.parquet_path.read_bytes()
            stem = Path(name).stem
            datasets.append(
                Dataset(
                    id=uuid.uuid4(),
                    workspace_id=uuid.uuid4(),
                    name=f"{stem} - {table.sheet_name}" if table.sheet_name else stem,
                    original_filename=name,
                    content_type="application/octet-stream",
                    size_bytes=source.stat().st_size,
                    upload_group_id=uuid.uuid4(),
                    original_storage_key=key,
                    parquet_storage_key=key,
                    parquet_size_bytes=table.parquet_path.stat().st_size,
                    sheet_name=table.sheet_name,
                    row_count=table.row_count,
                    column_count=table.column_count,
                    profile=table.profile,
                    status=DatasetStatus.READY,
                )
            )
    return datasets


async def run_case(case: EvalCase, base: Settings, workdir: Path) -> CaseResult:
    settings = base.model_copy(update=case.settings)
    storage = FakeStorage()
    datasets = load_datasets(case.datasets, storage, workdir)
    agent = AgentService(
        settings,
        build_chat_generator(settings),
        SubprocessExecutor(ExecutorLimits.from_settings(settings)),
        storage,
        # Evaluate what production runs: privacy masking on.
        detector=build_detector(settings.privacy_spacy_model, settings.privacy_score_threshold),
    )
    charts: list[ArtifactFile] = []

    async def record(file: ArtifactFile) -> Artifact:
        charts.append(file)
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def emit(_: AgentEvent) -> None:
        return None

    started = time.perf_counter()
    try:
        outcome = await agent.answer(
            case.question, history=[], datasets=datasets, record_artifact=record, emit=emit
        )
    except AgentUnavailableError as exc:
        return CaseResult(
            case.id, False, [f"LLM unavailable: {exc.message}"], 0, 0, 0, None, None, ""
        )
    result = score(
        case,
        outcome.answer,
        verified=outcome.verified,
        charts=len(charts),
        chart_types=[c.content_type for c in charts],
    )
    cost = estimate_cost(settings, outcome.model, outcome.prompt_tokens, outcome.completion_tokens)
    return CaseResult(
        id=case.id,
        passed=result.passed,
        problems=list(result.problems),
        latency_s=round(time.perf_counter() - started, 1),
        prompt_tokens=outcome.prompt_tokens,
        completion_tokens=outcome.completion_tokens,
        cost_usd=None if cost is None else float(cost),
        model=outcome.model,
        answer=outcome.answer,
    )


def markdown(results: list[CaseResult], pass_rate: float, threshold: float) -> str:
    verdict = "PASSED" if pass_rate >= threshold else "FAILED"
    lines = [
        f"## Bella evals: {verdict} ({pass_rate:.0%} passed, threshold {threshold:.0%})",
        "",
        "| Case | Result | Problems | Latency | Tokens (in/out) |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        problems = "; ".join(r.problems) or ""
        mark = "pass" if r.passed else "**fail**"
        tokens = f"{r.prompt_tokens}/{r.completion_tokens}"
        lines.append(f"| {r.id} | {mark} | {problems} | {r.latency_s}s | {tokens} |")
    total_in = sum(r.prompt_tokens for r in results)
    total_out = sum(r.completion_tokens for r in results)
    lines += ["", f"Total tokens: {total_in} in / {total_out} out."]
    return "\n".join(lines) + "\n"


def write_reports(out: Path, report: dict[str, Any], summary: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # Explicit UTF-8: answers contain characters (e.g. U+2212, the minus sign) that the
    # Windows default encoding cannot represent.
    (out / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out / "report.md").write_text(summary, encoding="utf-8")
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):  # shown on the workflow run
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary)


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", help="run only these case ids")
    parser.add_argument("--out", default="evals-report")
    parser.add_argument("--min-pass-rate", type=float, default=0.8)
    parser.add_argument("--concurrency", type=int, default=2)
    args = parser.parse_args(argv)

    settings = eval_settings()
    if not settings.llm_configured:
        missing = ", ".join(
            f"BELLA_{n.upper()}" for n in settings.missing_credentials(settings.llm_provider)
        )
        print(f"{missing} not set; evals need the real model.", file=sys.stderr)
        return 2
    cases = [c for c in CASES if not args.case or c.id in args.case]
    limit = asyncio.Semaphore(args.concurrency)

    async def bounded(case: EvalCase, workdir: Path) -> CaseResult:
        async with limit:
            print(f"running {case.id} ...", flush=True)
            result = await run_case(case, settings, workdir)
            print(
                f"  {'pass' if result.passed else 'FAIL'} {case.id} {result.problems}", flush=True
            )
            return result

    with tempfile.TemporaryDirectory() as tmp:
        results = await asyncio.gather(*(bounded(c, Path(tmp)) for c in cases))

    pass_rate = sum(r.passed for r in results) / len(results) if results else 0.0
    summary = markdown(list(results), pass_rate, args.min_pass_rate)
    report: dict[str, Any] = {
        "pass_rate": pass_rate,
        "threshold": args.min_pass_rate,
        "results": [asdict(r) for r in results],
    }
    await anyio.to_thread.run_sync(write_reports, Path(args.out), report, summary)
    print(summary)
    return 0 if pass_rate >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
