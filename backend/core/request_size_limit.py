from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

POLICY_UPLOAD_MAX_REQUEST_BYTES = 6 * 1024 * 1024
_POLICY_UPLOAD_PATH = "/api/v1/documents"


class _RequestBodyTooLarge(Exception):
    pass


class PolicyUploadRequestSizeLimitMiddleware:
    """Bound policy-upload request bodies before FastAPI parses multipart data."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = POLICY_UPLOAD_MAX_REQUEST_BYTES,
    ) -> None:
        if max_body_bytes < 1:
            raise ValueError("max_body_bytes must be positive.")
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or scope["path"].rstrip("/") != _POLICY_UPLOAD_PATH
        ):
            await self.app(scope, receive, send)
            return

        content_length = next(
            (
                value
                for name, value in scope.get("headers", [])
                if name.lower() == b"content-length"
            ),
            None,
        )
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = 0
            if declared_size > self.max_body_bytes:
                await self._respond_too_large(scope, receive, send)
                return

        received_bytes = 0

        async def receive_with_limit() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_body_bytes:
                    raise _RequestBodyTooLarge
            return message

        try:
            await self.app(scope, receive_with_limit, send)
        except _RequestBodyTooLarge:
            await self._respond_too_large(scope, receive, send)

    async def _respond_too_large(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        limit = (
            "6 MiB"
            if self.max_body_bytes == POLICY_UPLOAD_MAX_REQUEST_BYTES
            else f"{self.max_body_bytes}-byte"
        )
        response = JSONResponse(
            status_code=413,
            content={"detail": f"Upload request body exceeds the {limit} limit."},
        )
        await response(scope, receive, send)
