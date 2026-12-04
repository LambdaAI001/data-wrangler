"""Deep analysis: plan before working, review before answering.

Two short, tool-free model calls around the normal agent run:
- the planner turns the question and the datasets' shape into a numbered analysis plan,
  which the agent then follows (and the user sees);
- the reviewer checks the draft answer against the code that ran, with a senior
  analyst's checklist, and lists issues for the agent to fix once.

Both calls go through the same (privacy-guarded) generator as the agent. Either failing
never fails the answer: no plan means the agent works unplanned, an unreadable review
means the draft stands.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.agent.datasets import AgentDataset
from app.agent.usage import TokenUsage

logger = structlog.get_logger(__name__)

MAX_PLAN_STEPS = 7
MAX_ISSUES = 5
_TRACE_CHARS = 1_500
_COLUMNS = 40

_PLANNER = """\
You plan data analyses for a senior data analyst who will carry out your plan in Python.
Given the question and the datasets' columns, write a plan of 3 to 7 numbered steps.
Each step is one short imperative sentence (for example "Check for duplicate order ids").
Include the data checks that matter for this question, the method (and why it fits),
and the checks on the result. Output only the numbered steps."""

_REVIEWER = """\
You review a data analyst's draft answer before it reaches a business user. You see the
question, the plan, the code that ran with its output, and the draft answer. Check:
1. Every number in the answer appears in, or follows directly from, the code output.
2. Data problems (duplicates, missing or suppressed values, outliers, totals rows) were
   handled where they matter.
3. The method fits the question (controls for other factors when estimating an effect,
   trend-aware comparisons over time, censoring for ongoing durations, significance for
   differences).
4. The answer states its uncertainty and caveats, and does not claim more than the
   analysis shows.
Reply with JSON only: {"ok": true, "issues": []} when the answer is sound, otherwise
{"ok": false, "issues": ["specific issue and how to fix it", ...]} with at most 5 issues.
Do not raise style or formatting issues."""

REVISE_PROMPT = """\
A reviewer checked your answer and found these issues:
{issues}
Fix them, running code where needed, then give your corrected final answer in full."""

_STEP = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s*(.+?)\s*$")


@dataclass(frozen=True, slots=True)
class Plan:
    steps: list[str] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)


@dataclass(frozen=True, slots=True)
class Review:
    ok: bool = True
    issues: list[str] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)


def parse_plan(text: str) -> list[str]:
    steps = [m.group(1) for line in text.splitlines() if (m := _STEP.match(line))]
    return [s for s in steps if s][:MAX_PLAN_STEPS]


def parse_review(text: str) -> tuple[bool, list[str]]:
    """``(ok, issues)``; anything unreadable counts as "no issues" (the draft stands)."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        return True, []
    if not isinstance(data, dict):
        return True, []
    issues = [str(i).strip() for i in data.get("issues") or [] if str(i).strip()][:MAX_ISSUES]
    return (bool(data.get("ok", not issues)) and not issues), issues


def with_plan(question: str, steps: Sequence[str]) -> str:
    """The question as the agent receives it in deep mode."""
    if not steps:
        return question
    numbered = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
    return (
        f"{question}\n\nWork through this analysis plan, adapting it if the data calls for "
        f"it:\n{numbered}"
    )


class DeepAnalysis:
    def __init__(self, generator: ChatGenerator) -> None:
        self._generator = generator

    async def plan(self, question: str, datasets: Sequence[AgentDataset]) -> Plan:
        prompt = f"Question:\n{question}\n\nDatasets:\n{_describe(datasets)}"
        try:
            replies = await self._ask(_PLANNER, prompt, max_tokens=2048)
        except Exception as exc:  # noqa: BLE001  (an unplanned analysis still works)
            logger.warning("deep_plan_failed", error=repr(exc))
            return Plan()
        return Plan(parse_plan(_text(replies)), TokenUsage.of_replies(replies))

    async def review(
        self, question: str, steps: Sequence[str], trace: Sequence[dict[str, Any]], answer: str
    ) -> Review:
        plan = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) or "(no plan)"
        prompt = (
            f"Question:\n{question}\n\nPlan:\n{plan}\n\nCode and output:\n{_trace(trace)}\n\n"
            f"Draft answer:\n{answer}"
        )
        try:
            replies = await self._ask(_REVIEWER, prompt, max_tokens=4096)
        except Exception as exc:  # noqa: BLE001  (an unreviewed draft still stands)
            logger.warning("deep_review_failed", error=repr(exc))
            return Review()
        ok, issues = parse_review(_text(replies))
        return Review(ok, issues, TokenUsage.of_replies(replies))

    async def _ask(self, system: str, prompt: str, max_tokens: int) -> list[ChatMessage]:
        result = await self._generator.run_async(  # type: ignore[attr-defined]
            messages=[ChatMessage.from_system(system), ChatMessage.from_user(prompt)],
            generation_kwargs={"temperature": 0.1, "max_tokens": max_tokens},
        )
        replies: list[ChatMessage] = result.get("replies") or []
        return replies


def _text(replies: list[ChatMessage]) -> str:
    return replies[0].text or "" if replies else ""


def _describe(datasets: Sequence[AgentDataset]) -> str:
    lines = []
    for d in datasets:
        columns = d.profile.get("columns") or []
        shown = ", ".join(f"{c.get('name')} ({c.get('dtype')})" for c in columns[:_COLUMNS])
        more = f", +{len(columns) - _COLUMNS} more" if len(columns) > _COLUMNS else ""
        lines.append(f"- {d.variable} ({d.name}, {d.row_count} rows): {shown}{more}")
    return "\n".join(lines) or "(no datasets)"


def _trace(trace: Sequence[dict[str, Any]]) -> str:
    parts = []
    for entry in trace:
        if entry.get("tool") != "run_python":
            continue
        code = str(entry.get("arguments", {}).get("code", ""))[:_TRACE_CHARS]
        output = str(entry.get("output", ""))[:_TRACE_CHARS]
        parts.append(f"```python\n{code}\n```\nOutput:\n{output}")
    return "\n\n".join(parts) or "(no code ran)"
