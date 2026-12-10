"""Where each figure in an answer came from ("no number without code")."""

from typing import Any

import pytest

from app.agent.figures import CONTEXT, check_figures, tool_texts


@pytest.mark.parametrize(
    ("answer", "printed"),
    [
        ("Total 55,251.", "55251"),
        ("Mean KES 1,379.59 (about 1,380).", "1379.591667"),
        ("South had 35.3% of sales.", "0.35301"),
        ("Revenue reached KES 1.2M.", "1234567"),
        ("Revenue reached 1.23 million.", "1234567"),
        ("Claims cost 4.5bn.", "4512345678.9"),
        ("About 15k customers.", "15432"),
        ("Down -3.75 points.", "-3.75"),
    ],
)
def test_figures_written_as_an_analyst_would_are_found(answer: str, printed: str) -> None:
    check = check_figures(answer, {"run1": printed}, [])

    assert check.unsupported == []
    assert set(check.sources.values()) == {"run1"}


@pytest.mark.parametrize(
    ("answer", "printed", "unsupported"),
    [
        ("Mean 1,378.", "1379.591667", ["1378"]),  # not a rounding of the value
        ("Up 55.25%.", "0.5525", []),  # a share printed as a fraction
        ("Up 55.26%.", "0.5525", ["55.26"]),
        ("Revenue reached KES 1.3M.", "1234567", ["1.3"]),  # wrong scaled rounding
        ("Mean 1,379.6 and share 35.4%.", "1379.591667 0.35301", ["35.4"]),
    ],
)
def test_figures_that_do_not_follow_from_the_output_are_unsupported(
    answer: str, printed: str, unsupported: list[str]
) -> None:
    assert check_figures(answer, {"run1": printed}, []).unsupported == unsupported


def test_prose_numbers_units_years_and_conventions_are_not_checked() -> None:
    answer = (
        "Over 3 steps and 12 months in 2026, per 1,000 people and each 100 of spend, "
        "below 0.05 with a 95% interval."
    )

    check = check_figures(answer, {}, [])

    assert check == check_figures("", {}, [])


def test_context_is_credited_before_any_run_and_runs_in_order() -> None:
    check = check_figures(
        "Earlier 48, now 61.25 and 70.5.",
        {"a": "print(x)\n61.25", "b": "61.25 70.5"},
        ["It was 48."],
    )

    assert check.sources == {"48": CONTEXT, "61.25": "a", "70.5": "b"}


def test_tool_texts_cover_successful_calls_with_their_arguments() -> None:
    trace: list[dict[str, Any]] = [
        {"call_id": "1", "tool": "describe_dataset", "arguments": {"dataset": "df"}, "output": ""},
        {"call_id": "2", "tool": "run_python", "arguments": {"code": "x = 750"}, "output": "1"},
        {"call_id": "3", "tool": "run_python", "arguments": {"code": "y"}, "is_error": True},
    ]

    texts = tool_texts(trace, {"1": '{"rows": 10342}'})

    assert set(texts) == {"1", "2"}  # the failed run makes nothing known
    assert "10342" in texts["1"]  # the model saw the full output, not the trace's copy
    assert "750" in texts["2"]  # a constant in code that ran
