"""The privacy record and its views: partly hidden values, counts-only audit details."""

import pytest

from app.privacy.report import audit_details, build_record, hide, partly_hidden
from app.privacy.vault import PrivacyVault
from tests.privacy.fakes import FakeDetector


@pytest.mark.parametrize(
    ("value", "entity", "expected"),
    [
        ("Jane Wanjiru", "PERSON", "Ja•• Wa•••••"),
        ("+254 712 345 678", "PHONE_NUMBER", "+254 ••• ••• 678"),
        ("MTR/2024/001", "POLICY_NUMBER", "MTR/••••/001"),
        ("A012345678Z", "KE_KRA_PIN", "A0••••••78Z"),
        ("23456789", "KE_NATIONAL_ID", "23•••789"),
        ("Al", "PERSON", "Al"),
    ],
)
def test_values_are_partly_hidden(value: str, entity: str, expected: str) -> None:
    assert hide(value, entity) == expected


def test_record_holds_values_and_the_question_as_the_model_saw_it() -> None:
    vault = PrivacyVault(FakeDetector())
    vault.mask("Top claimant: Jane Wanjiru")

    record = build_record(vault, "What did Jane Wanjiru claim?")

    assert record["counts"] == {"PERSON": 1}
    assert record["total"] == 1
    assert record["values"][0]["value"] == "Jane Wanjiru"
    assert record["truncated"] is False
    assert record["question_seen"] == "What did <PERSON_1> claim?"


def test_default_view_hides_values_and_audit_gets_counts_only() -> None:
    vault = PrivacyVault(FakeDetector())
    vault.mask("Jane Wanjiru")
    record = build_record(vault, "q")

    hidden = partly_hidden(record)

    assert hidden is not None
    assert hidden["values"][0]["value"] == "Ja•• Wa•••••"
    assert hidden["revealed"] is False
    assert record["values"][0]["value"] == "Jane Wanjiru"  # the saved record is unchanged
    assert audit_details(record) == {"counts": {"PERSON": 1}, "total": 1}
    assert partly_hidden(None) is None
