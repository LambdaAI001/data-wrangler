"""Checking an import query before it is sent to a customer's database."""

import re

from app.core.errors import BadRequestError

_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_STRING = re.compile(r"'(?:[^']|'')*'")
_FIRST_WORD = re.compile(r"^\s*(\w+)", re.IGNORECASE)
_WRITES = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|call|exec|execute"
    r"|copy|into)\b",
    re.IGNORECASE,
)


def validate_query(query: str, max_chars: int = 50_000) -> str:
    """Accept exactly one SELECT (or WITH ... SELECT) statement; return it trimmed.

    This is a guard against mistakes, not the security boundary: imports also run in
    read-only transactions where supported, and the connection's account should only
    have read rights. Keywords inside string literals and comments are ignored.
    """
    text = query.strip().rstrip(";").strip()
    if not text:
        raise BadRequestError("The query is empty.")
    if len(text) > max_chars:
        raise BadRequestError("The query is too long.")
    code = _STRING.sub("''", _BLOCK_COMMENT.sub(" ", _LINE_COMMENT.sub(" ", text)))
    if ";" in code:
        raise BadRequestError("Only one statement is allowed.")
    first = _FIRST_WORD.match(code)
    if first is None or first.group(1).lower() not in ("select", "with"):
        raise BadRequestError("Only SELECT queries can be imported.")
    if _WRITES.search(code):
        raise BadRequestError("The query must only read data (no INSERT, UPDATE, SELECT INTO…).")
    return text
