"""Outermost layer: request id, trailing-slash tolerance, the last-resort 500 and the completion log.

Port of the first half of `backend/src/app.ts` (pino-http request id, `request.completed`,
`errorHandler`). It sits inside Starlette's own 500 handler on purpose, so a crashed request still
gets `X-Request-Id`, the sanitized body and a `request.completed` line.
"""

import json
import re
import time
import traceback
import zlib
from uuid import uuid4

import sentry_sdk
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import mark_error_code
from tessera.lib.logging import log


_STORY_ID = re.compile(r"/stories/([^/?]+)")
_CONNECTOR_ID = re.compile(r"/connectors/([^/?]+)")


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return match.group(1) if match else None


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Node joins repeated headers with ", "; a present-but-empty id is echoed as empty.
        sent_ids = Headers(scope=scope).getlist("x-request-id")
        request_id = ", ".join(sent_ids) if sent_ids else str(uuid4())
        raw_path = scope.get("raw_path")
        original = raw_path.decode("latin-1") if raw_path else scope["path"]
        original = original.split("?", 1)[0]
        query = scope["query_string"].decode("latin-1")
        original_url = original + (f"?{query}" if query else "")
        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        # Express routing is non-strict: `/health/` is `/health`.
        path = scope["path"]
        if len(path) > 1 and path.endswith("/"):
            scope = {**scope, "path": path[:-1]}

        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                MutableHeaders(scope=message)["X-Request-Id"] = request_id
            elif message["type"] == "http.response.body" and scope["method"] == "HEAD":
                message = {**message, "body": b""}
            await send(message)

        try:
            # express.json() runs before routing and rate limits, with strict JSON and a 100 KiB cap.
            headers = Headers(scope=scope)
            if headers.get("content-type", "").split(";", 1)[0].strip().lower() == "application/json":
                body = bytearray()
                async for chunk in Request(scope, receive).stream():
                    if len(body) + len(chunk) > 100 * 1024:
                        raise ValueError("request entity too large")
                    body.extend(chunk)
                replayed = b""
                if body:
                    raw = _decoded_body(bytes(body), headers)
                    text = _decode_charset(raw, headers)
                    if text.lstrip()[:1] not in ("{", "["):
                        raise ValueError("JSON body must be an object or array")
                    json.loads(text, parse_constant=_invalid_json_constant)
                    replayed = text.encode()
                original_receive = receive
                delivered = False

                async def replay_body() -> Message:
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": replayed, "more_body": False}
                    return await original_receive()

                receive = replay_body
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            mark_error_code(scope, "internal_error")
            sentry_sdk.capture_exception(exc)  # caught here, so Sentry's ASGI hook never sees it; a no-op with no DSN
            # The cause belongs in the operator's log, not in the body.
            log(
                "error",
                "request.failed",
                requestId=request_id,
                method=scope["method"],
                path=original_url,
                error=str(exc),
                stack=traceback.format_exc(),
            )
            if not response_started:
                await JSONResponse({"error": "Internal server error"}, status_code=500)(scope, receive, send_with_id)

        log(
            "error" if status >= 500 else "warn" if status >= 400 else "info",
            "request.completed",
            requestId=request_id,
            connectorId=_first(_CONNECTOR_ID, original_url),
            storyId=_first(_STORY_ID, original_url),
            durationMs=round((time.perf_counter() - started) * 1000, 2),
            resultStatus=status,
            errorCode=state.get("error_code") or (f"http_{status}" if status >= 400 else None),
            method=scope["method"],
            path=original_url,
        )


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _decoded_body(body: bytes, headers: Headers) -> bytes:
    limit = 100 * 1024
    encoding = headers.get("content-encoding", "identity").lower()
    if encoding in ("gzip", "deflate"):
        # Cap while inflating: a tiny compressed body must not expand without bound like Express's raw-body.
        decoder = zlib.decompressobj(zlib.MAX_WBITS | 16 if encoding == "gzip" else zlib.MAX_WBITS)
        body = decoder.decompress(body, limit + 1)
        if not decoder.eof or decoder.unconsumed_tail or len(body) > limit:
            raise ValueError("request entity too large or incomplete")
    elif encoding != "identity":
        raise ValueError(f"unsupported content encoding: {encoding}")
    if len(body) > limit:
        raise ValueError("request entity too large")
    return body


def _decode_charset(body: bytes, headers: Headers) -> str:
    # body-parser accepts utf-* only and defaults to utf-8; anything else is an internal 500.
    charset = "utf-8"
    for part in headers.get("content-type", "").split(";")[1:]:
        name, _, value = part.strip().partition("=")
        if name.lower() == "charset":
            charset = value.strip().strip('"')
    if not charset.lower().startswith("utf-"):
        raise ValueError(f"unsupported charset: {charset}")
    return body.decode("utf-8-sig" if charset.lower() in ("utf-8", "utf8") else charset)
