"""Figures check and earlier-work notes (pure functions)."""

from app.agent.earlier_work import EarlierAnswer, earlier_work_context, with_earlier_work
from app.agent.figures import figures, unverified_figures


def test_figures_ignore_formatting() -> None:
    assert figures("KES 1,869.29 and 950.00, up 96.77% (+5%)") == {"1869.29", "950", "96.77", "5"}
    assert figures("df2 and v1.2 are names, not figures") == set()


def test_unverified_figures() -> None:
    known = ["South rose from KES 950.00 to KES 1,869.29 (96.77%)."]
    assert unverified_figures("You're welcome!", known) == []
    assert unverified_figures("South grew 96.77%, from 950 to 1869.29.", known) == []
    assert unverified_figures("Over 3 steps and 12 months.", known) == []  # everyday prose
    assert unverified_figures("North grew 28.3% to 1,539.", known) == ["1539", "28.3"]
    assert unverified_figures("Rounded, about 97%.", known) == []  # 96.77 rounded


def test_roundings_of_printed_figures_count_as_printed() -> None:
    printed = ["mean 1379.591667  share 0.3530  total 55250.92"]
    assert unverified_figures("Mean KES 1,379.59 (about 1,380).", printed) == []
    assert unverified_figures("South had 35.3% of sales.", printed) == []  # 0.3530 as a %
    assert unverified_figures("Total 55,251.", printed) == []
    # Different figures, or a rounding that is wrong, still count as new.
    assert unverified_figures("Mean 1,379.6 and share 35.4%.", printed) == ["35.4"]
    assert unverified_figures("Mean 1,378.", printed) == ["1378"]
    assert unverified_figures("Up 55.25%.", printed) == ["55.25"]  # not 0.5525 printed


def test_years_and_conventional_levels_are_not_figures() -> None:
    # Seen live: a "thank you" reply offering a 2026 forecast and a p-value explanation
    # were sent back to run code because of these.
    assert unverified_figures("Shall I forecast 2026?", []) == []
    assert unverified_figures("Below 0.05 (or 0.1, 0.01) is small; a 95% interval.", []) == []
    assert unverified_figures("About 2,140 units, p = 0.04.", []) == ["0.04", "2140"]


def _answer(question: str, code: str, output: str = "out") -> EarlierAnswer:
    return EarlierAnswer(
        question, [{"tool": "run_python", "arguments": {"code": code}, "output": output}]
    )


def test_notes_keep_the_newest_answers_within_limits() -> None:
    answers = [_answer("q1", "code_one"), _answer("q2", "code_two"), _answer("q3", "code_three")]

    two = earlier_work_context(answers, max_answers=2, max_chars=10_000)
    assert "code_one" not in two
    assert two.index("code_two") < two.index("code_three")  # oldest first, as they happened
    assert "Earlier answer 3, to: q3" in two

    tight = earlier_work_context(answers, max_answers=3, max_chars=len(two) // 2 + 1)
    assert "code_three" in tight
    assert "code_two" not in tight

    assert earlier_work_context(answers, max_answers=0, max_chars=10_000) == ""


def test_long_code_and_output_are_cut() -> None:
    note = earlier_work_context([_answer("q", "x" * 5_000, "y" * 5_000)], 3, 100_000)
    assert "[… cut]" in note
    assert len(note) < 3_000


def test_answers_without_successful_code_have_no_note() -> None:
    failed = EarlierAnswer(
        "q", [{"tool": "run_python", "arguments": {"code": "1/0"}, "is_error": True}]
    )
    assert earlier_work_context([failed], 3, 10_000) == ""
    assert with_earlier_work("question", "") == "question"
