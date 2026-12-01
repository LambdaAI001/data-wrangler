"""Connector building blocks: query checks, egress rules, credential encryption, writer."""

from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from pydantic import SecretStr

from app.connectors.egress import EgressDeniedError, checked_address
from app.connectors.secrets import SecretBox, SecretsNotConfiguredError, generate_key
from app.connectors.sql import validate_query
from app.connectors.writer import write_parquet
from app.core.errors import BadRequestError

# --- queries ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM sales",
        "  select region, sum(amount) from sales group by 1;  ",
        "WITH t AS (SELECT 1 AS x) SELECT x FROM t",
        "SELECT 'drop table; insert' AS note -- a comment with delete\nFROM t",
        "SELECT updated_at, call_count FROM events",  # write words inside identifiers
    ],
)
def test_read_queries_are_accepted(query: str) -> None:
    assert validate_query(query).lower().startswith(("select", "with"))


@pytest.mark.parametrize(
    "query",
    [
        "",
        "DELETE FROM sales",
        "SELECT 1; DROP TABLE sales",
        "UPDATE sales SET amount = 0",
        "SELECT * INTO backup FROM sales",
        "WITH gone AS (DELETE FROM sales RETURNING *) SELECT * FROM gone",
        "EXEC sp_who",
    ],
)
def test_anything_but_one_read_is_rejected(query: str) -> None:
    with pytest.raises(BadRequestError):
        validate_query(query)


# --- egress -----------------------------------------------------------------------------


def _resolver(*addresses: str):  # type: ignore[no-untyped-def]
    return lambda host, port: list(addresses)


@pytest.mark.parametrize(
    "address",
    ["10.0.0.5", "172.18.0.3", "192.168.1.20", "127.0.0.1", "169.254.169.254", "::1", "fd00::1"],
    ids=["10/8", "docker", "home", "loopback", "cloud-metadata", "ipv6-loopback", "ipv6-ula"],
)
def test_internal_addresses_are_blocked(address: str) -> None:
    with pytest.raises(EgressDeniedError):
        checked_address(
            "db.example.com",
            5432,
            allowed_hosts=[],
            allowed_networks=[],
            resolver=_resolver(address),
        )


def test_public_address_is_returned_for_connecting() -> None:
    address = checked_address(
        "db.example.com",
        5432,
        allowed_hosts=[],
        allowed_networks=[],
        resolver=_resolver("8.8.8.8"),
    )
    assert address == "8.8.8.8"


def test_one_internal_address_among_public_ones_is_enough_to_block() -> None:
    with pytest.raises(EgressDeniedError):
        checked_address(
            "db.example.com",
            5432,
            allowed_hosts=[],
            allowed_networks=[],
            resolver=_resolver("8.8.8.8", "10.1.2.3"),
        )


def test_operators_can_allow_hosts_and_networks() -> None:
    by_host = checked_address(
        "warehouse.internal",
        5432,
        allowed_hosts=["WAREHOUSE.internal"],
        allowed_networks=[],
        resolver=_resolver("10.9.9.9"),
    )
    by_network = checked_address(
        "reporting.vpn",
        5432,
        allowed_hosts=[],
        allowed_networks=["10.9.0.0/16"],
        resolver=_resolver("10.9.1.1"),
    )
    assert (by_host, by_network) == ("10.9.9.9", "10.9.1.1")


def test_unresolvable_host_is_a_clear_error() -> None:
    def fail(host: str, port: int) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(BadRequestError, match="Could not resolve"):
        checked_address("nope.invalid", 5432, allowed_hosts=[], allowed_networks=[], resolver=fail)


# --- credentials ------------------------------------------------------------------------


def test_credentials_round_trip_and_survive_key_rotation() -> None:
    old, new = SecretStr(generate_key()), SecretStr(generate_key())
    token = SecretBox([old]).encrypt("s3cret")

    rotated = SecretBox([new, old])

    assert b"s3cret" not in token
    assert rotated.decrypt(token) == "s3cret"
    assert SecretBox([new]).decrypt(rotated.encrypt("next")) == "next"


def test_removed_key_cannot_decrypt() -> None:
    token = SecretBox([SecretStr(generate_key())]).encrypt("s3cret")
    with pytest.raises(SecretsNotConfiguredError):
        SecretBox([SecretStr(generate_key())]).decrypt(token)


def test_no_key_means_connections_are_unavailable() -> None:
    with pytest.raises(SecretsNotConfiguredError):
        SecretBox([])


# --- writer -----------------------------------------------------------------------------


def test_writer_merges_batches_whose_types_differ(tmp_path: Path) -> None:
    batches: list[tuple[list[str], list[tuple[Any, ...]]]] = [
        (["id", "amount", "id"], [(1, None, 9), (2, None, 9)]),  # amount all NULL here
        (["id", "amount", "id"], [(3, 12.5, 9)]),
    ]

    rows = write_parquet(iter(batches), tmp_path / "out.parquet", tmp_path)

    frame = pd.read_parquet(tmp_path / "out.parquet").sort_values("id")
    assert rows == 3
    assert list(frame.columns) == ["id", "amount", "id_2"]
    assert frame["amount"].tolist()[2] == 12.5
