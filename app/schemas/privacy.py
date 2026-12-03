"""Privacy API models: what Bella masks, and (for admins) how much it has masked."""

from pydantic import BaseModel


class MaskedEntityRead(BaseModel):
    type: str
    label: str
    example: str


class PrivacyPolicy(BaseModel):
    enabled: bool
    engine: str
    masked: list[MaskedEntityRead]
    not_masked: list[str]


class PrivacyStats(BaseModel):
    days: int
    answers_protected: int
    values_masked: int
    by_type: dict[str, int]
