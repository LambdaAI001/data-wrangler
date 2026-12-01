"""Reject oversized request bodies before they are parsed or spooled to disk."""

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import PayloadTooLargeError, error_response


class BodySizeLimitMiddleware:
    """Enforce a maximum body size per request.

    A declared ``Content-Length`` over the limit is refused at once. Bodies without one
    (chunked uploads) are counted as they arrive and cut off when they pass the limit.
    Pure ASGI, so streaming responses are not buffered.
    """

    def __init__(
        self, app: ASGIApp, *, default_limit: int, upload_path: str, upload_limit: int
    ) -> None:
        self.app = app
        self.default_limit = default_limit
        self.upload_path = upload_path.rstrip("/")
        self.upload_limit = upload_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS", "DELETE"):
            await self.app(scope, receive, send)
            return

        is_upload = scope["path"].rstrip("/") == self.upload_path
        limit = self.upload_limit if is_upload else self.default_limit
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            response = error_response(
                413,
                PayloadTooLargeError.code,
                "The request body is too large.",
                {"max_bytes": limit},
            )
            await response(scope, receive, send)
            return

        received = 0
        exceeded = False
        response_started = False

        async def counting_receive() -> Message:
            nonlocal received, exceeded
            if exceeded:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Raising here would not work: FastAPI turns any error while parsing
                    # a body into a generic 400. Instead the app is told the client went
                    # away, its response is dropped, and the 413 is sent below.
                    exceeded = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if exceeded:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except Exception:
            if not exceeded:
                raise
        if exceeded and not response_started:
            response = error_response(
                413,
                PayloadTooLargeError.code,
                "The request body is too large.",
                {"max_bytes": limit},
            )
            await response(scope, receive, send)
