"""Reversible masking: stable placeholders, exact known values, caching."""

from app.privacy.vault import KnownValue, MaskedValue, PrivacyVault
from tests.privacy.fakes import FakeDetector


def test_masks_and_unmasks_round_trip_with_stable_placeholders() -> None:
    vault = PrivacyVault(FakeDetector())
    text = "Jane Wanjiru emailed jane@example.com; Peter Otieno replied to Jane Wanjiru."

    masked = vault.mask(text)

    assert masked == "<PERSON_1> emailed <EMAIL_ADDRESS_1>; <PERSON_2> replied to <PERSON_1>."
    assert vault.unmask(masked) == text
    assert vault.counts == {"PERSON": 2, "EMAIL_ADDRESS": 1}
    assert vault.total == 3


def test_same_value_keeps_its_placeholder_across_texts() -> None:
    vault = PrivacyVault(FakeDetector())
    vault.mask("Jane Wanjiru")
    assert vault.mask("Top customer: Jane Wanjiru") == "Top customer: <PERSON_1>"


def test_masking_is_cached_and_idempotent() -> None:
    detector = FakeDetector()
    vault = PrivacyVault(detector)
    masked = vault.mask("Call Jane Wanjiru")
    vault.mask("Call Jane Wanjiru")
    assert detector.calls == 1
    assert vault.mask(masked) == masked


def test_known_values_are_masked_exactly_as_whole_words() -> None:
    vault = PrivacyVault(FakeDetector())
    vault.add_known(
        {
            "23456789": KnownValue("KE_NATIONAL_ID", "people.id_no"),
            "MTR/2024/001": KnownValue("POLICY_NUMBER", "people.policy_no"),
            "No": KnownValue("PERSON", "people.name"),
        }
    )

    masked = vault.mask("23456789 holds MTR/2023/001 and MTR/2024/001; 123456789 is not an ID. No.")

    assert masked == (
        "<KE_NATIONAL_ID_1> holds MTR/2023/001 and <POLICY_NUMBER_1>; 123456789 is not an ID. No."
    )


def test_unknown_placeholders_and_plain_text_are_left_alone() -> None:
    vault = PrivacyVault(FakeDetector())
    assert vault.unmask("<PERSON_9> and a < b") == "<PERSON_9> and a < b"


def test_nested_values_are_masked_and_unmasked() -> None:
    vault = PrivacyVault(FakeDetector())
    masked = vault.mask_value(
        {"code": "df[df.name == 'Jane Wanjiru']", "n": 3, "tags": ["Mary Akinyi"]}
    )
    assert masked == {"code": "df[df.name == '<PERSON_1>']", "n": 3, "tags": ["<PERSON_2>"]}
    assert vault.unmask_value(masked)["code"] == "df[df.name == 'Jane Wanjiru']"


def test_each_masked_value_is_recorded_with_how_it_was_found() -> None:
    vault = PrivacyVault(FakeDetector())
    vault.add_known({"23456789": KnownValue("KE_NATIONAL_ID", "people.id_no")})
    vault.mask("Jane Wanjiru has ID 23456789. Jane Wanjiru again.")

    assert vault.masked_values == [
        MaskedValue("<PERSON_1>", "Jane Wanjiru", "PERSON", "pattern", None, 1.0),
        MaskedValue(
            "<KE_NATIONAL_ID_1>", "23456789", "KE_NATIONAL_ID", "column", "people.id_no", 1.0
        ),
    ]
