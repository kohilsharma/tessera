"""Outermost layer: request id, trailing-slash tolerance, the last-resort 500 and the completion log.

Port of the first half of `backend/src/app.ts` (pino-http request id, `request.completed`,
`errorHandler`). It sits inside Starlette's own 500 handler on purpose, so a crashed request still
gets `X-Request-Id`, the sanitized body and a `request.completed` line.
"""

import time
import traceback
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tessera.lib.encoding import JSONResponse
from tessera.lib.logging import log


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
        state["original_path"] = original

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
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            state["error_code"] = "internal_error"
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
            durationMs=round((time.perf_counter() - started) * 1000, 2),
            resultStatus=status,
            errorCode=state.get("error_code") or (f"http_{status}" if status >= 400 else None),
            method=scope["method"],
            path=original_url,
        )
