"""The privacy record saved with an answer, and the views of it others may see.

Saved (full): counts by type, every masked value with its placeholder and how it was
found, and the question as the model received it. The API shows values partly hidden
(``Ja•• Wa•••••``) unless the user reveals them, which is audited; the audit trail itself
only ever gets the counts.
"""

from dataclasses import asdict
from typing import Any

from app.privacy.vault import PrivacyVault

MAX_REPORTED_VALUES = 500
_HIDE = "•"


def build_record(vault: PrivacyVault, question: str) -> dict[str, Any]:
    values = vault.masked_values
    return {
        "counts": vault.counts,
        "total": vault.total,
        "values": [asdict(v) for v in values[:MAX_REPORTED_VALUES]],
        "truncated": len(values) > MAX_REPORTED_VALUES,
        "question_seen": vault.mask(question),
    }


def audit_details(record: dict[str, Any]) -> dict[str, Any]:
    """Counts only: the audit trail never holds personal data."""
    return {"counts": record.get("counts", {}), "total": record.get("total", 0)}


def partly_hidden(record: dict[str, Any] | None) -> dict[str, Any] | None:
    """The record as the API returns it by default: values partly hidden."""
    if record is None:
        return None
    hidden = dict(record)
    hidden["values"] = [
        {**item, "value": hide(str(item.get("value", "")), str(item.get("entity", "")))}
        for item in record.get("values") or []
        if isinstance(item, dict)
    ]
    hidden["revealed"] = False
    return hidden


def hide(value: str, entity: str) -> str:
    """Enough to recognise a value, not enough to read it.

    Names keep the first two letters of each word ("Ja•• Wa•••••"); other values keep a
    quarter at the start and their last three characters ("+254 ••• ••• 678"). Spaces and
    separators stay, so the shape is still clear.
    """
    if entity == "PERSON":
        return " ".join(word[:2] + _HIDE * max(len(word) - 2, 0) for word in value.split(" "))
    keep_head = max(1, len(value) // 4)
    keep_tail = 3 if len(value) > 6 else 1
    out = []
    for index, char in enumerate(value):
        visible = index < keep_head or index >= len(value) - keep_tail
        out.append(char if visible or not char.isalnum() else _HIDE)
    return "".join(out)
