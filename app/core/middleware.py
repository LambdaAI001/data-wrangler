"""Request context middleware: request IDs and access logging.

Written as pure ASGI middleware (not ``BaseHTTPMiddleware``) so it does not buffer
streaming responses, which Bella relies on for streaming agent answers.
"""

import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")

logger = structlog.get_logger("bella.access")


@dataclass(frozen=True, slots=True)
class RequestMeta:
    """Who is calling, for the audit trail. Not logged on every line (user agents are long)."""

    request_id: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None


_request_meta: ContextVar[RequestMeta] = ContextVar("request_meta", default=RequestMeta())  # noqa: B039


def current_request_meta() -> RequestMeta:
    return _request_meta.get()


def _resolve_request_id(scope: Scope) -> str:
    """Reuse a caller-supplied request ID only if it is safe to log."""
    incoming = Headers(scope=scope).get(REQUEST_ID_HEADER)
    if incoming and _VALID_REQUEST_ID.fullmatch(incoming):
        return incoming
    return uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _resolve_request_id(scope)
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        client = scope.get("client")
        _request_meta.set(
            RequestMeta(
                request_id=request_id,
                # The direct peer. Behind a proxy this is the proxy; trusting
                # X-Forwarded-For needs an explicit proxy allow-list (deployment phase).
                ip_address=client[0] if client else None,
                user_agent=(Headers(scope=scope).get("user-agent") or "")[:512] or None,
            )
        )

        status_code = 500
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, request_id)
            await send(message)

        # Context is cleared at the start of each request, not the end, so the outermost
        # 500 handler (which runs after this middleware unwinds) can still read request_id.
        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            logger.info(
                "http_request",
                method=scope["method"],
                path=scope["path"],
                status_code=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
