"""Eval reports: the outside-code figure count in the run summary and the comparison."""

from tests.evals.cases import CASES, SMOKE
from tests.evals.compare import summary_table
from tests.evals.run import CaseResult, cache_hit_rate, markdown, outside_code_summary


def _result(case_id: str, outside: int | None) -> CaseResult:
    return CaseResult(case_id, "basic", "sales", True, [], 1.0, 10, 5, None, "m", "a", outside)


def test_run_summary_shows_figures_outside_code() -> None:
    text = markdown([_result("a", 0), _result("b", 4), _result("c", None)], 1.0, 0.8)

    assert "| Outside code |" in text
    assert "| a | basic | pass |  | 1.0s | 10/5 | 0% | 0 | 0 |" in text
    assert "| c | basic | pass |  | 1.0s | 10/5 | 0% | 0 | - |" in text
    assert "Figures outside code: 4 across 2 answers (median 2; 1 answers had none)." in text


def test_summary_without_counts_says_not_measured() -> None:
    assert outside_code_summary([None, None]) == "Figures outside code: not measured."


def test_comparison_handles_reports_from_before_the_count() -> None:
    old = {"provider": "nvidia", "model": "old", "results": [_row("a", None)]}
    new = {"provider": "gemini", "model": "new", "results": [_row("a", 3), _row("b", 0)]}

    rows = summary_table([old, new])

    assert rows[2].endswith("| 0% | unpriced | - |")
    assert rows[3].endswith("| 3 in 2 answers |")


def _row(case_id: str, outside: int | None) -> dict[str, object]:
    row: dict[str, object] = {
        "id": case_id,
        "level": "basic",
        "passed": True,
        "latency_s": 1.0,
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "cost_usd": None,
    }
    if outside is not None:
        row["figures_outside_code"] = outside
    return row


def test_run_summary_reports_cache_use_steps_and_cost() -> None:
    cheap = CaseResult(
        "a",
        "basic",
        "sales",
        True,
        [],
        1.0,
        1_000,
        50,
        0.002,
        "m",
        "x",
        0,
        cached_prompt_tokens=800,
        steps=4,
        failed_steps=1,
    )
    sent_back = CaseResult(
        "b",
        "senior",
        "sales",
        False,
        ["wrong"],
        2.0,
        1_000,
        50,
        0.003,
        "m",
        "y",
        2,
        cached_prompt_tokens=200,
        steps=6,
        reprompted=True,
    )

    text = markdown([cheap, sent_back], 0.5, 0.8)

    assert "| a | basic | pass |  | 1.0s | 1000/50 | 80% | 4 (1 failed) | 0 |" in text
    assert cache_hit_rate([cheap, sent_back]) == 0.5
    assert "Prompt cache: 50% of prompt tokens served from cache." in text
    assert "Steps: median 5, 1 failed in all; 1 answers sent back" in text
    assert "Cost: $0.0050 for 2 priced answers." in text


def test_the_smoke_suite_names_real_cases_across_levels() -> None:
    by_id = {case.id: case for case in CASES}
    assert set(SMOKE) <= set(by_id)
    assert {by_id[case_id].level for case_id in SMOKE} == {"basic", "analyst", "senior"}
