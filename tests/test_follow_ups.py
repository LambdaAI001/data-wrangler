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


def test_skips_overlong_lines() -> None:
    assert parse_follow_ups("x" * 200 + "\nShort one?", "q") == ["Short one?"]
