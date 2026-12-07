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
from collections.abc import Mapping, Sequence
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
# What the reviewer sees of the code that ran. Results are usually printed last, so a long
# output keeps its start and its end. The newest runs are kept first within the total.
_CODE_CHARS = 3_000
_OUTPUT_HEAD_CHARS = 1_000
_OUTPUT_TAIL_CHARS = 3_000
_TRACE_TOTAL_CHARS = 40_000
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
        self,
        question: str,
        steps: Sequence[str],
        trace: Sequence[dict[str, Any]],
        answer: str,
        outputs: Mapping[str, str] | None = None,
    ) -> Review:
        """Review ``answer``; ``outputs`` are full outputs by call id (else the trace's)."""
        plan = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) or "(no plan)"
        code_and_output = _trace(trace, outputs or {})
        prompt = (
            f"Question:\n{question}\n\nPlan:\n{plan}\n\nCode and output:\n{code_and_output}\n\n"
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


def _head_tail(text: str, head: int, tail: int) -> str:
    if len(text) <= head + tail:
        return text
    cut = len(text) - head - tail
    return f"{text[:head]}\n[… {cut} characters cut …]\n{text[-tail:]}"


def _trace(trace: Sequence[dict[str, Any]], outputs: Mapping[str, str]) -> str:
    """The code runs for the reviewer, newest kept first within the total, oldest shown first."""
    parts: list[str] = []
    used = 0
    runs = [entry for entry in trace if entry.get("tool") == "run_python"]
    for entry in reversed(runs):
        code = str(entry.get("arguments", {}).get("code", ""))[:_CODE_CHARS]
        output = outputs.get(str(entry.get("call_id")), str(entry.get("output", "")))
        output = _head_tail(output, _OUTPUT_HEAD_CHARS, _OUTPUT_TAIL_CHARS)
        part = f"```python\n{code}\n```\nOutput:\n{output}"
        if parts and used + len(part) > _TRACE_TOTAL_CHARS:
            parts.append(f"[{len(runs) - len(parts)} earlier runs not shown]")
            break
        parts.append(part)
        used += len(part)
    return "\n\n".join(reversed(parts)) or "(no code ran)"
