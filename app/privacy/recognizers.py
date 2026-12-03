"""Recognizers Presidio does not ship: Kenyan identifiers and insurance references.

Formats that are ambiguous on their own (a 7-8 digit ID looks like an amount) score too
low to count unless a context word ("ID", "passport", "policy"...) is nearby; Presidio's
context enhancer then lifts them over the threshold. Whole columns of such values are
caught by column detection instead (see ``columns.py``).
"""

import re

from presidio_analyzer import EntityRecognizer, Pattern, PatternRecognizer
from presidio_analyzer.predefined_recognizers import PhoneRecognizer

# Below the default threshold on its own; context words add enough to pass it.
_NEEDS_CONTEXT = 0.05

# Insurance references in free text: an upper-case prefix, then digits, optionally with
# / or - parts (MTR/2024/001234, CLM-0098123, POL123456). Bare numbers never match: next
# to the word "claims" they are usually amounts. Pure-digit reference columns are masked
# through the column scan instead (``claim_no``, ``policy_number``).
_REFERENCE = r"\b[A-Z]{2,6}[-/]?\d{3,}(?:[-/][A-Z0-9]{1,8}){0,4}\b"

# Presidio's default flags without IGNORECASE.
_CASE_SENSITIVE = re.DOTALL | re.MULTILINE

# National formats for Kenya and its neighbours; "+"-prefixed numbers match for any country.
_PHONE_REGIONS = ("KE", "UG", "TZ", "RW")


def custom_recognizers() -> list[EntityRecognizer]:
    return [
        # Presidio's default phone recognizer does not cover Kenyan numbers.
        PhoneRecognizer(supported_regions=_PHONE_REGIONS),
        PatternRecognizer(
            supported_entity="KE_KRA_PIN",
            name="KenyaKraPinRecognizer",
            # A or P, nine digits, a letter: specific enough to trust without context.
            patterns=[Pattern("kra pin", r"\b[AP]\d{9}[A-Z]\b", 0.85)],
            context=["kra", "pin", "tax"],
            global_regex_flags=_CASE_SENSITIVE,  # real PINs are upper case
        ),
        PatternRecognizer(
            supported_entity="KE_NATIONAL_ID",
            name="KenyaNationalIdRecognizer",
            patterns=[Pattern("national id", r"\b\d{7,8}\b", _NEEDS_CONTEXT)],
            context=["id", "national", "identity", "idno", "id_no", "huduma"],
        ),
        PatternRecognizer(
            supported_entity="KE_PASSPORT",
            name="KenyaPassportRecognizer",
            patterns=[Pattern("passport", r"\b[A-Z]{1,2}\d{6,8}\b", _NEEDS_CONTEXT)],
            context=["passport"],
            global_regex_flags=_CASE_SENSITIVE,
        ),
        PatternRecognizer(
            supported_entity="POLICY_NUMBER",
            name="PolicyNumberRecognizer",
            patterns=[Pattern("policy", _REFERENCE, _NEEDS_CONTEXT)],
            context=["policy", "policyno", "policy_no", "pol"],
            global_regex_flags=_CASE_SENSITIVE,  # prefixes are upper case
        ),
        PatternRecognizer(
            supported_entity="CLAIM_NUMBER",
            name="ClaimNumberRecognizer",
            patterns=[Pattern("claim", _REFERENCE, _NEEDS_CONTEXT)],
            context=["claim", "claimno", "claim_no", "clm"],
            global_regex_flags=_CASE_SENSITIVE,  # prefixes are upper case
        ),
    ]
