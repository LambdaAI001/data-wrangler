"""Compare eval runs (one report.json per model) side by side.

    uv run python -m tests.evals.compare evals/laguna evals/gemini-3.8-flash [--out FILE]

Prints a markdown summary: pass rates overall and by level, speed, tokens and cost per
model, then which cases each model passed.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

from tests.evals.cases import CASES
from tests.evals.scoring import score

LEVELS = ("basic", "analyst", "senior")


def load(run_dir: str, rescore: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = json.loads((Path(run_dir) / "report.json").read_text(encoding="utf-8"))
    if rescore:
        for result in report["results"]:
            _rescore(result)
    return report


def _rescore(result: dict[str, Any]) -> None:
    """Score a saved answer against the current case. What text cannot show (whether code
    ran, whether a chart was made) is carried over from the original scoring."""
    case = next((c for c in CASES if c.id == result["id"]), None)
    if case is None or not result.get("answer"):
        return
    before = " ".join(result["problems"])
    charted = "no chart produced" not in before
    interactive = charted and "no interactive" not in before
    scored = score(
        case,
        result["answer"],
        verified="unverified" not in before,
        charts=1 if charted else 0,
        chart_types=["application/vnd.vegalite.v6+json"] if interactive else ["image/png"],
    )
    result["passed"], result["problems"] = scored.passed, list(scored.problems)


def _rate(results: list[dict[str, Any]], level: str | None = None) -> str:
    group = [r for r in results if level is None or r.get("level") == level]
    if not group:
        return "-"
    passed = sum(1 for r in group if r["passed"])
    return f"{passed}/{len(group)} ({passed / len(group):.0%})"


def summary_table(reports: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| Model | Overall | Basic | Analyst | Senior | Median time | Total time "
        "| Tokens (in/out) | Cached | Cost | Outside code |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for report in reports:
        results = report["results"]
        latencies = [r["latency_s"] for r in results if r["latency_s"]]
        costs = [r["cost_usd"] for r in results if r.get("cost_usd") is not None]
        tokens_in = sum(r["prompt_tokens"] for r in results)
        tokens_out = sum(r["completion_tokens"] for r in results)
        # Older reports predate the count.
        outside = [c for r in results if (c := r.get("figures_outside_code")) is not None]
        cached = sum(r.get("cached_prompt_tokens", 0) for r in results)
        lines.append(
            f"| {report['provider']}/{report['model']} | {_rate(results)} | "
            + " | ".join(_rate(results, level) for level in LEVELS)
            + f" | {statistics.median(latencies) if latencies else 0:.0f}s | {sum(latencies):.0f}s"
            + f" | {tokens_in:,}/{tokens_out:,} | "
            + (f"{cached / tokens_in:.0%} | " if tokens_in else "- | ")
            + (f"${sum(costs):.2f}" if costs else "unpriced")
            + (f" | {sum(outside)} in {len(outside)} answers |" if outside else " | - |")
        )
    return lines


def case_grid(reports: list[dict[str, Any]]) -> list[str]:
    names = [report["model"] for report in reports]
    lines = ["| Case | Level | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    by_model = [{r["id"]: r for r in report["results"]} for report in reports]
    for case_id in sorted({cid for results in by_model for cid in results}):
        level = next((m[case_id].get("level", "") for m in by_model if case_id in m), "")
        marks = ["pass" if m.get(case_id, {}).get("passed") else "**fail**" for m in by_model]
        lines.append(f"| {case_id} | {level} | " + " | ".join(marks) + " |")
    return lines


def compare(run_dirs: list[str], rescore: bool = False) -> str:
    reports = [load(d, rescore) for d in run_dirs]
    lines = [
        "## Bella evals: model comparison",
        "",
        *summary_table(reports),
        "",
        *case_grid(reports),
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", help="eval output directories (each with report.json)")
    parser.add_argument("--out", help="also write the comparison to this file")
    parser.add_argument(
        "--rescore", action="store_true", help="re-score saved answers against the current cases"
    )
    args = parser.parse_args(argv)
    text = compare(args.runs, args.rescore)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
