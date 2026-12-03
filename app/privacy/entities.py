"""What Bella masks before text reaches the language model: the single source of truth.

The API serves this list to the web app, so the UI always shows exactly what is masked.
Dates, locations, amounts and nationality are deliberately *not* masked: analysis needs
them, and on their own they do not identify a person.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MaskedEntity:
    type: str
    """Presidio entity type; also the placeholder prefix the model sees (``<PERSON_1>``)."""
    label: str
    example: str


MASKED_ENTITIES: tuple[MaskedEntity, ...] = (
    MaskedEntity("PERSON", "Names", "Jane Wanjiru"),
    MaskedEntity("EMAIL_ADDRESS", "Email addresses", "jane@example.com"),
    MaskedEntity("PHONE_NUMBER", "Phone numbers", "+254 712 345 678"),
    MaskedEntity("CREDIT_CARD", "Card numbers", "4111 1111 1111 1111"),
    MaskedEntity("IBAN_CODE", "Bank account numbers (IBAN)", "GB82 WEST 1234 5698 7654 32"),
    MaskedEntity("IP_ADDRESS", "IP addresses", "192.168.10.24"),
    MaskedEntity("KE_NATIONAL_ID", "Kenyan national ID numbers", "ID no. 23456789"),
    MaskedEntity("KE_KRA_PIN", "KRA PINs", "A012345678Z"),
    MaskedEntity("KE_PASSPORT", "Passport numbers", "Passport AK0123456"),
    MaskedEntity("POLICY_NUMBER", "Policy numbers", "Policy MTR/2024/001234"),
    MaskedEntity("CLAIM_NUMBER", "Claim numbers", "Claim CLM-0098123"),
)

ENTITY_TYPES: tuple[str, ...] = tuple(e.type for e in MASKED_ENTITIES)

NOT_MASKED: tuple[str, ...] = ("Dates", "Locations", "Amounts", "Nationality")
