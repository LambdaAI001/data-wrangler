"""Run the evaluation suite against the real LLM. Spends tokens.

    uv run python -m tests.evals.run [--case ID ...] [--out DIR]
    uv run python -m tests.evals.run --provider gemini --model gemini-3.8-flash --out evals/gemini

Uses the real agent, ingestion and code executor, with in-memory storage: no database
or other services are needed. Writes ``report.json`` and ``report.md`` to ``--out`` and
exits non-zero when the pass rate is below ``--min-pass-rate`` (LLM answers vary, so the
bar is a rate, not every case).
"""

import argparse
import asyncio
import json
import os
import statistics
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
from app.privacy.detector import PiiDetector, build_detector
from app.services.ingestion import format_of, prepare_tables
from app.services.usage import estimate_cost
from tests.evals.cases import CASES
from tests.evals.model import EvalCase
from tests.evals.scoring import score
from tests.fakes import FakeStorage

DATA = Path(__file__).with_name("data")


@dataclass
class CaseResult:
    id: str
    level: str
    domain: str
    passed: bool
    problems: list[str]
    latency_s: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None
    model: str | None
    answer: str
    figures_outside_code: int | None = None
    """Figures in the answer found in none of its code or output (None: no answer)."""


def eval_settings(env_file: str | None = None, **overrides: Any) -> Settings:
    """Real LLM settings from the environment (and ``env_file``, when it exists);
    placeholders for services the run never uses."""
    path = env_file if env_file and Path(env_file).exists() else None
    return Settings(
        _env_file=path,
        **overrides,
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


async def run_case(
    case: EvalCase, base: Settings, workdir: Path, detector: PiiDetector
) -> CaseResult:
    settings = base.model_copy(update=case.settings)
    storage = FakeStorage()
    datasets = load_datasets(case.datasets, storage, workdir)
    agent = AgentService(
        settings,
        build_chat_generator(settings),
        SubprocessExecutor(ExecutorLimits.from_settings(settings)),
        storage,
        detector=detector,  # evaluate what production runs: privacy masking on
    )
    charts: list[ArtifactFile] = []

    async def record(file: ArtifactFile) -> Artifact:
        charts.append(file)
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def emit(_: AgentEvent) -> None:
        return None

    started = time.perf_counter()
    problem: str | None = None
    try:
        # The same limit the app puts on a turn: a stuck answer fails, never blocks the run.
        with anyio.fail_after(settings.agent_run_timeout_s):
            outcome = await agent.answer(
                case.question, history=[], datasets=datasets, record_artifact=record, emit=emit
            )
    except AgentUnavailableError as exc:
        problem = f"LLM unavailable: {exc.message}"
    except TimeoutError:
        problem = f"no answer within {settings.agent_run_timeout_s:.0f}s"
    if problem is not None:
        return CaseResult(
            case.id,
            case.level,
            case.domain,
            False,
            [problem],
            0,
            0,
            0,
            None,
            None,
            "",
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
        level=case.level,
        domain=case.domain,
        passed=result.passed,
        problems=list(result.problems),
        latency_s=round(time.perf_counter() - started, 1),
        prompt_tokens=outcome.prompt_tokens,
        completion_tokens=outcome.completion_tokens,
        cost_usd=None if cost is None else float(cost),
        model=outcome.model,
        answer=outcome.answer,
        figures_outside_code=outcome.figures_outside_code,
    )


def by_level(results: list[CaseResult]) -> dict[str, dict[str, float]]:
    """Pass rate per level (basic, analyst, senior)."""
    out: dict[str, dict[str, float]] = {}
    for level in ("basic", "analyst", "senior"):
        group = [r for r in results if r.level == level]
        if group:
            passed = sum(r.passed for r in group)
            out[level] = {"passed": passed, "cases": len(group), "rate": passed / len(group)}
    return out


def outside_code_summary(counts: list[int | None]) -> str:
    """One line on figures computed outside code, across the answers that have a count."""
    known = [c for c in counts if c is not None]
    if not known:
        return "Figures outside code: not measured."
    clean = sum(1 for c in known if c == 0)
    return (
        f"Figures outside code: {sum(known)} across {len(known)} answers "
        f"(median {statistics.median(known):g}; {clean} answers had none)."
    )


def markdown(results: list[CaseResult], pass_rate: float, threshold: float, job: str = "") -> str:
    verdict = "PASSED" if pass_rate >= threshold else "FAILED"
    levels = ", ".join(
        f"{level} {int(v['passed'])}/{int(v['cases'])}" for level, v in by_level(results).items()
    )
    lines = [
        f"## Bella evals {job}: {verdict} ({pass_rate:.0%} passed, threshold {threshold:.0%})",
        "",
        f"By level: {levels}.",
        "",
        "| Case | Level | Result | Problems | Latency | Tokens (in/out) | Outside code |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        problems = "; ".join(r.problems) or ""
        mark = "pass" if r.passed else "**fail**"
        tokens = f"{r.prompt_tokens}/{r.completion_tokens}"
        outside = "-" if r.figures_outside_code is None else str(r.figures_outside_code)
        lines.append(
            f"| {r.id} | {r.level} | {mark} | {problems} | {r.latency_s}s | {tokens} | {outside} |"
        )
    total_in = sum(r.prompt_tokens for r in results)
    total_out = sum(r.completion_tokens for r in results)
    lines += ["", f"Total tokens: {total_in} in / {total_out} out."]
    lines.append(outside_code_summary([r.figures_outside_code for r in results]))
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
    parser.add_argument("--env-file", default=".env", help="read settings from this file too")
    parser.add_argument("--provider", help="override BELLA_LLM_PROVIDER for this run")
    parser.add_argument("--model", help="override BELLA_LLM_MODEL for this run")
    args = parser.parse_args(argv)

    overrides: dict[str, Any] = {"llm_provider": args.provider} if args.provider else {}
    if args.model:
        overrides["llm_model"] = args.model
    if args.provider or args.model:
        # Measure the chosen model alone: a fallback would answer its failures for it.
        overrides["llm_fallback_model"] = None
    settings = eval_settings(args.env_file, **overrides)
    if not settings.llm_configured:
        missing = ", ".join(
            f"BELLA_{n.upper()}" for n in settings.missing_credentials(settings.llm_provider)
        )
        print(f"{missing} not set; evals need the real model.", file=sys.stderr)
        return 2
    cases = [c for c in CASES if not args.case or c.id in args.case]
    limit = asyncio.Semaphore(args.concurrency)
    detector = await anyio.to_thread.run_sync(
        build_detector, settings.privacy_spacy_model, settings.privacy_score_threshold
    )

    async def bounded(case: EvalCase, workdir: Path) -> CaseResult:
        async with limit:
            print(f"running {case.id} ...", flush=True)
            result = await run_case(case, settings, workdir, detector)
            print(
                f"  {'pass' if result.passed else 'FAIL'} {case.id} {result.problems}", flush=True
            )
            return result

    with tempfile.TemporaryDirectory() as tmp:
        results = await asyncio.gather(*(bounded(c, Path(tmp)) for c in cases))

    pass_rate = sum(r.passed for r in results) / len(results) if results else 0.0
    job = f"{settings.llm_provider.value}/{settings.llm_model}"
    summary = markdown(list(results), pass_rate, args.min_pass_rate, job)
    report: dict[str, Any] = {
        "provider": settings.llm_provider.value,
        "model": settings.llm_model,
        "pass_rate": pass_rate,
        "by_level": by_level(list(results)),
        "threshold": args.min_pass_rate,
        "results": [asdict(r) for r in results],
    }
    await anyio.to_thread.run_sync(write_reports, Path(args.out), report, summary)
    print(summary)
    return 0 if pass_rate >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
