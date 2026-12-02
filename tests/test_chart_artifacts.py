"""The API's own checks on chart artifacts (the runner and sandbox are not trusted)."""

import json

import pytest

from app.executor.artifacts import check_renderable, is_acceptable, is_vegalite, parse_spec


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("application/vnd.vegalite.v5+json", True),
        ("application/vnd.vegalite.v6+json", True),
        ("application/vnd.vegalite+json", False),
        ("application/vnd.vegalite.v6+json; charset=utf-8", False),
        ("application/json", False),
        ("image/png", False),
    ],
)
def test_recognises_vegalite_content_types(content_type: str, expected: bool) -> None:
    assert is_vegalite(content_type) is expected


@pytest.mark.parametrize(
    "spec",
    [
        {"data": {"url": "https://example.com/x.csv"}},
        {"layer": [{"mark": "image", "encoding": {"url": {"field": "u"}}}]},
        {"usermeta": {"deep": [[{"url": "file:///etc/passwd"}]]}},
    ],
)
def test_specs_with_a_url_key_anywhere_are_rejected(spec: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="external"):
        parse_spec(json.dumps(spec).encode())
    assert not is_acceptable("application/vnd.vegalite.v6+json", json.dumps(spec).encode())


def test_a_url_as_a_value_is_fine() -> None:
    # Only keys matter: a data value that happens to be called "url" loads nothing.
    spec = {"datasets": {"d": [{"name": "url"}]}, "encoding": {"x": {"field": "url"}}}
    assert parse_spec(json.dumps(spec).encode()) == spec


@pytest.mark.parametrize("data", [b"[1, 2]", b"{nope", b"\xff\xfe", b"[" * 100_000])
def test_malformed_specs_are_rejected(data: bytes) -> None:
    with pytest.raises(ValueError):  # noqa: PT011  (several distinct messages)
        parse_spec(data)


def test_png_must_really_be_a_png() -> None:
    assert is_acceptable("image/png", b"\x89PNG\r\n")
    assert not is_acceptable("image/png", b"<svg/>")
    assert not is_acceptable("text/html", b"<html>")


def test_renderable_specs_are_capped_by_rows_and_have_no_generators() -> None:
    small = {"datasets": {"a": [{"x": 1}] * 3}, "layer": [{"data": {"values": [{"x": 1}] * 2}}]}
    check_renderable(small, max_rows=5)

    with pytest.raises(ValueError, match="6 rows"):
        check_renderable({**small, "data": {"values": [{"x": 2}]}}, max_rows=5)
    with pytest.raises(ValueError, match="generators"):
        check_renderable({"data": {"sequence": {"start": 0, "stop": 1e9}}}, max_rows=5)
