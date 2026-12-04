"""Parsing suggested follow-up questions out of model text."""

from app.agent.follow_ups import parse_follow_ups


def test_strips_bullets_numbers_and_quotes() -> None:
    text = '1. "Which region grew fastest?"\n- What about 2024?\n* Show it as a chart\n'
    assert parse_follow_ups(text, "q") == [
        "Which region grew fastest?",
        "What about 2024?",
        "Show it as a chart",
    ]


def test_drops_the_original_question_duplicates_headers_and_extras() -> None:
    text = "Here are some ideas:\nTotal sales?\ntotal sales?\nWhat was net worth?\nA?\nB?\nC?\n"
    assert parse_follow_ups(text, "What was net worth?") == ["Total sales?", "A?", "B?"]


def test_drops_questions_cut_off_at_the_token_limit() -> None:
    text = "Which region had the highest total revenue?\nWhich products contributed most to"
    assert parse_follow_ups(text, "q", truncated=True) == [
        "Which region had the highest total revenue?"
    ]
    # Fragments go even when the cut-off was not reported.
    assert parse_follow_ups("How does price differ by smoker?\nIn which", "q") == [
        "How does price differ by smoker?"
    ]


def test_skips_overlong_lines() -> None:
    assert parse_follow_ups("x" * 200 + "\nShort one?", "q") == ["Short one?"]
