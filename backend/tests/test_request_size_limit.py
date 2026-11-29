from __future__ import annotations

import asyncio
import json

from starlette.types import Message, Receive, Scope, Send

from core.request_size_limit import (
    POLICY_UPLOAD_MAX_REQUEST_BYTES,
    PolicyUploadRequestSizeLimitMiddleware,
)


def _scope(
    *,
    path: str = "/api/v1/documents",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Scope:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }


def test_declared_oversized_upload_is_rejected_before_body_is_read() -> None:
    max_body_bytes = 8
    events: list[Message] = []
    app_called = False
    receive_called = False

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal app_called
        app_called = True

    async def receive() -> Message:
        nonlocal receive_called
        receive_called = True
        return {"type": "http.request", "body": b"too large", "more_body": False}

    async def send(message: Message) -> None:
        events.append(message)

    middleware = PolicyUploadRequestSizeLimitMiddleware(
        app,
        max_body_bytes=max_body_bytes,
    )
    scope = _scope(headers=[(b"content-length", b"9")])

    asyncio.run(middleware(scope, receive, send))

    assert not app_called
    assert not receive_called
    assert events[0]["status"] == 413
    assert json.loads(events[1]["body"]) == {
        "detail": "Upload request body exceeds the 8-byte limit."
    }


def test_request_limit_allows_a_max_file_with_multipart_overhead() -> None:
    body = b"x" * (5 * 1024 * 1024 + 128 * 1024)
    assert len(body) < POLICY_UPLOAD_MAX_REQUEST_BYTES
    app_called = False

    async def app(_scope: Scope, receive: Receive, _send: Send) -> None:
        nonlocal app_called
        message = await receive()
        assert message["body"] == body
        app_called = True

    async def receive() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(_message: Message) -> None:
        return None

    middleware = PolicyUploadRequestSizeLimitMiddleware(app)
    scope = _scope(
        headers=[(b"content-length", str(len(body)).encode())],
    )

    asyncio.run(middleware(scope, receive, send))

    assert app_called


def test_streamed_oversized_upload_is_stopped_before_excess_reaches_parser() -> None:
    max_body_bytes = 8
    incoming = [
        {"type": "http.request", "body": b"123456", "more_body": True},
        {"type": "http.request", "body": b"789", "more_body": True},
        {"type": "http.request", "body": b"remaining upload", "more_body": False},
    ]
    receive_calls = 0
    parser_received: list[bytes] = []
    events: list[Message] = []

    async def app(_scope: Scope, receive: Receive, _send: Send) -> None:
        while True:
            message = await receive()
            parser_received.append(message.get("body", b""))
            if not message.get("more_body", False):
                return

    async def receive() -> Message:
        nonlocal receive_calls
        message = incoming[receive_calls]
        receive_calls += 1
        return message

    async def send(message: Message) -> None:
        events.append(message)

    middleware = PolicyUploadRequestSizeLimitMiddleware(
        app,
        max_body_bytes=max_body_bytes,
    )

    asyncio.run(middleware(_scope(), receive, send))

    assert receive_calls == 2
    assert parser_received == [b"123456"]
    assert events[0]["status"] == 413
    assert json.loads(events[1]["body"]) == {
        "detail": "Upload request body exceeds the 8-byte limit."
    }


def test_chunked_oversized_upload_without_content_length_is_rejected() -> None:
    max_body_bytes = 8
    incoming = [
        {"type": "http.request", "body": b"123456", "more_body": True},
        {"type": "http.request", "body": b"789", "more_body": True},
        {"type": "http.request", "body": b"X", "more_body": False},
    ]
    receive_calls = 0
    parser_received: list[bytes] = []
    events: list[Message] = []

    async def app(_scope: Scope, receive: Receive, _send: Send) -> None:
        while True:
            message = await receive()
            parser_received.append(message.get("body", b""))
            if not message.get("more_body", False):
                return

    async def receive() -> Message:
        nonlocal receive_calls
        message = incoming[receive_calls]
        receive_calls += 1
        return message

    async def send(message: Message) -> None:
        events.append(message)

    middleware = PolicyUploadRequestSizeLimitMiddleware(
        app,
        max_body_bytes=max_body_bytes,
    )

    asyncio.run(middleware(_scope(), receive, send))

    assert receive_calls == 2
    assert parser_received == [b"123456"]
    assert events[0]["status"] == 413


def test_declared_content_length_smaller_than_stream_is_checked_again() -> None:
    max_body_bytes = 8
    incoming = [
        {"type": "http.request", "body": b"123456", "more_body": True},
        {"type": "http.request", "body": b"789", "more_body": True},
    ]
    receive_calls = 0
    events: list[Message] = []

    async def app(_scope: Scope, receive: Receive, _send: Send) -> None:
        await receive()
        await receive()

    async def receive() -> Message:
        nonlocal receive_calls
        message = incoming[receive_calls]
        receive_calls += 1
        return message

    async def send(message: Message) -> None:
        events.append(message)

    middleware = PolicyUploadRequestSizeLimitMiddleware(
        app,
        max_body_bytes=max_body_bytes,
    )
    scope = _scope(headers=[(b"content-length", b"1")])

    asyncio.run(middleware(scope, receive, send))

    assert receive_calls == 2
    assert events[0]["status"] == 413


def test_request_at_exact_limit_is_allowed() -> None:
    body = b"x" * POLICY_UPLOAD_MAX_REQUEST_BYTES
    app_called = False

    async def app(_scope: Scope, receive: Receive, _send: Send) -> None:
        nonlocal app_called
        message = await receive()
        assert message["body"] == body
        app_called = True

    async def receive() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(_message: Message) -> None:
        return None

    middleware = PolicyUploadRequestSizeLimitMiddleware(app)
    scope = _scope(
        headers=[(b"content-length", str(POLICY_UPLOAD_MAX_REQUEST_BYTES).encode())],
    )

    asyncio.run(middleware(scope, receive, send))

    assert app_called


def test_size_limit_does_not_apply_to_other_methods() -> None:
    app_called = False

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal app_called
        app_called = True

    async def receive() -> Message:
        raise AssertionError("The middleware should not consume document route bodies.")

    async def send(_message: Message) -> None:
        return None

    middleware = PolicyUploadRequestSizeLimitMiddleware(app)
    scope = _scope(
        headers=[(b"content-length", b"999999")],
    )
    scope["method"] = "GET"

    asyncio.run(middleware(scope, receive, send))

    assert app_called


def test_size_limit_does_not_apply_to_authentication_routes() -> None:
    app_called = False

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal app_called
        app_called = True

    async def receive() -> Message:
        raise AssertionError("The middleware should not consume auth request bodies.")

    async def send(_message: Message) -> None:
        return None

    middleware = PolicyUploadRequestSizeLimitMiddleware(
        app,
        max_body_bytes=8,
    )
    scope = _scope(
        path="/api/v1/auth/login",
        headers=[(b"content-length", b"9")],
    )

    asyncio.run(middleware(scope, receive, send))

    assert app_called
