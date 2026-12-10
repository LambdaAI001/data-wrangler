"""Privacy API models: what Bella masks, and (for admins) how much it has masked."""

from pydantic import BaseModel, Field


class MaskedEntityRead(BaseModel):
    type: str
    label: str
    example: str


class PrivacyPolicy(BaseModel):
    enabled: bool
    engine: str
    masked: list[MaskedEntityRead]
    not_masked: list[str]
    min_group_size_default: int = Field(
        description="Aggregates over fewer rows than this of data about people are hidden "
        "from the AI model, unless the workspace sets its own minimum (0: off)."
    )


class MaskedValueRead(BaseModel):
    token: str
    value: str
    entity: str
    method: str
    detail: str | None
    score: float


class RevealedValues(BaseModel):
    """The full values masked in one answer (shown on request; each reveal is audited)."""

    values: list[MaskedValueRead]


class PrivacyStats(BaseModel):
    days: int
    answers_protected: int
    values_masked: int
    by_type: dict[str, int]
