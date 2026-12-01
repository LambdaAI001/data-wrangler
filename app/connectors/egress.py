"""Which hosts connections may reach.

A connection is a request from inside Bella's network to an address a user chose. Left
open, it could reach Bella's own Postgres or Redis, other internal services, or a cloud
metadata endpoint (169.254.169.254). So only public addresses are allowed, unless an
operator allowlists specific hosts or networks.
"""

import ipaddress
import socket
from collections.abc import Callable, Sequence

from app.core.errors import BadRequestError

Resolver = Callable[[str, int], list[str]]


class EgressDeniedError(BadRequestError):
    code = "connection_host_not_allowed"


def resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def checked_address(
    host: str,
    port: int,
    *,
    allowed_hosts: Sequence[str],
    allowed_networks: Sequence[str],
    resolver: Resolver = resolve,
) -> str:
    """Resolve ``host`` and return the address to connect to, or raise if it is not allowed.

    Every resolved address must pass, and the caller connects to the returned address
    itself, so DNS cannot answer differently between the check and the connection.
    """
    try:
        addresses = resolver(host, port)
    except OSError as exc:
        raise BadRequestError(f"Could not resolve host '{host}'.") from exc
    if not addresses:
        raise BadRequestError(f"Could not resolve host '{host}'.")

    networks = [ipaddress.ip_network(n, strict=False) for n in allowed_networks]
    host_allowed = host.lower() in {h.lower() for h in allowed_hosts}
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if host_allowed or any(ip in network for network in networks):
            continue
        if not ip.is_global:
            raise EgressDeniedError(
                f"'{host}' resolves to a private or internal address. An operator can "
                "allow it with BELLA_CONNECTION_ALLOWED_HOSTS or _NETWORKS.",
            )
    return addresses[0]
