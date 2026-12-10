"""Detection with the real spaCy model and Bella's recognizers (loaded once, ~4 s)."""

from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from app.privacy.columns import entity_from_name, entity_from_values
from app.privacy.detector import PiiDetector, build_detector
from app.privacy.scan import scan_profile


@pytest.fixture(scope="module")
def detector() -> PiiDetector:
    return build_detector("en_core_web_lg", 0.4)


def _found(detector: PiiDetector, text: str) -> list[tuple[str, str]]:
    return [(text[s.start : s.end], s.entity) for s in detector.detect(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Jane Wanjiru (jane.w@example.com, +254 712 345 678) has KRA PIN A012345678Z.",
            [
                ("Jane Wanjiru", "PERSON"),
                ("jane.w@example.com", "EMAIL_ADDRESS"),
                ("+254 712 345 678", "PHONE_NUMBER"),
                ("A012345678Z", "KE_KRA_PIN"),
            ],
        ),
        (
            "Call 0712345678 about policy MTR/2024/001234 and claim CLM-0098123.",
            [
                ("0712345678", "PHONE_NUMBER"),
                ("MTR/2024/001234", "POLICY_NUMBER"),
                ("CLM-0098123", "CLAIM_NUMBER"),
            ],
        ),
        (
            "Her national ID number is 23456789 and passport AK0123456.",
            [("23456789", "KE_NATIONAL_ID"), ("AK0123456", "KE_PASSPORT")],
        ),
        (
            "Card 4111 1111 1111 1111, IBAN GB82 WEST 1234 5698 7654 32, IP 192.168.10.24.",
            [
                ("4111 1111 1111 1111", "CREDIT_CARD"),
                ("GB82 WEST 1234 5698 7654 32", "IBAN_CODE"),
                ("192.168.10.24", "IP_ADDRESS"),
            ],
        ),
        ("  name  sales\n0  Peter Otieno  1200", [("Peter Otieno", "PERSON")]),
    ],
)
def test_detects_personal_data(
    detector: PiiDetector, text: str, expected: list[tuple[str, str]]
) -> None:
    assert _found(detector, text) == expected


def test_leaves_analysis_values_alone(detector: PiiDetector) -> None:
    text = (
        "Household net worth was 2616621 in 2025 (up 44.25% since 2024-01-01). "
        "Sales in Nairobi and Mombasa reached KES 1,465.78; Kenyan and Ugandan customers."
    )
    assert _found(detector, text) == []


def test_classifies_columns_by_name() -> None:
    assert entity_from_name("Customer Name") == "PERSON"
    assert entity_from_name("policy_no") == "POLICY_NUMBER"
    assert entity_from_name("ClaimNumber") == "CLAIM_NUMBER"
    assert entity_from_name("claim_number") == "CLAIM_NUMBER"
    assert entity_from_name("claim_amount") is None
    assert entity_from_name("region_name") is None
    assert entity_from_name("KRA PIN") == "KE_KRA_PIN"
    assert entity_from_name("msisdn") == "PHONE_NUMBER"


def test_classifies_columns_by_values(detector: PiiDetector) -> None:
    people = [
        "Jane Wanjiru",
        "Peter Otieno",
        "Mary Akinyi",
        "John Kamau",
        "Grace Njeri",
        "Ali Hassan",
    ]
    assert entity_from_values(detector, "holder", people) == "PERSON"
    ids = ["23456789", "31234567", "29876543", "27654321", "33445566"]
    assert entity_from_values(detector, "national_id_number", ids) == "KE_NATIONAL_ID"
    regions = ["North", "South", "West", "East", "Central"]
    assert entity_from_values(detector, "region", regions) is None


def test_upload_scan_marks_personal_data_columns(detector: PiiDetector, tmp_path: Path) -> None:
    path = tmp_path / "t.parquet"
    pd.DataFrame(
        {
            "insured": ["Jane Wanjiru", "Peter Otieno", "Mary Akinyi", "John Kamau", "Grace Njeri"],
            "policy_no": ["P1", "P2", "P3", "P4", "P5"],
            "premium": [100.0, 200.0, 150.0, 120.0, 90.0],
            "region": ["North", "South", "West", "East", "North"],
        }
    ).to_parquet(path)
    profile: dict[str, Any] = {
        "columns": [
            {"name": "insured", "dtype": "object"},
            {"name": "policy_no", "dtype": "object"},
            {"name": "premium", "dtype": "float64"},
            {"name": "region", "dtype": "object"},
        ]
    }

    scan_profile(detector, path, profile)

    assert profile["pii_scanned"] is True
    assert [c.get("pii") for c in profile["columns"]] == ["PERSON", "POLICY_NUMBER", None, None]


def test_printed_tables_of_dates_and_amounts_are_left_alone(detector: PiiDetector) -> None:
    # Regression: digit runs across columns ("2024-01    1200") were read as phone numbers.
    sales = pd.DataFrame(
        [
            ("North", "2024-01", 1200.00),
            ("South", "2024-03", 1375.94),
            ("West", "2025-10", 1465.78),
        ],
        columns=["region", "month", "sales_kes"],
    ).to_string()
    balance = pd.DataFrame(
        {
            "Period": [2007.03, 2025.03],
            "Inst_sector_code": [511, 800],
            "Values": ["949278", "2616621"],
        }
    ).to_string()
    assert _found(detector, f"Monthly sales by region:\n{sales}\n\n{balance}") == []


def test_international_numbers_with_a_plus_prefix_are_found(detector: PiiDetector) -> None:
    assert _found(detector, "Call +44 20 7946 0958 or +1 212 555 0123.") == [
        ("+44 20 7946 0958", "PHONE_NUMBER"),
        ("+1 212 555 0123", "PHONE_NUMBER"),
    ]


def test_single_words_in_data_are_not_taken_for_names(detector: PiiDetector) -> None:
    # Regression: spaCy tagged a region label and a statistics key as people.
    text = '[{"units": 100, "region": "North", "sales_kes": 1200}] {"75%": 126.0, "max": 156.0}'
    assert _found(detector, text) == []
    assert _found(detector, "Ask Jane Wanjiru, not Max.") == [("Jane Wanjiru", "PERSON")]


def test_claim_amounts_are_not_taken_for_claim_numbers(detector: PiiDetector) -> None:
    # Regression: next to "claims", amounts matched the reference pattern.
    text = (
        "Total claims were 1,200,000 KES; claims_kes 150000 for the largest claim, KES 90000 next."
    )
    assert _found(detector, text) == []


def test_numbers_do_not_flood_the_log(
    detector: PiiDetector, caplog: pytest.LogCaptureFixture
) -> None:
    # spaCy labels counts and percentages; each one used to log "not mapped" warnings.
    with caplog.at_level("WARNING", logger="presidio-analyzer"):
        detector.detect("38.2% of 1,309 passengers survived; 500 of them, 3 times more.")

    assert not [r for r in caplog.records if "not mapped" in r.getMessage()]
