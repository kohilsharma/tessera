"""Rate limits applied by path before routing, as `backend/src/app.ts` mounts them.

Auth and generation share the reference's Redis bucket per client address (D15). Each path still
uses its own limit. A request counts even when it goes on to fail validation or auth.
"""

import math
import re
import time
from dataclasses import dataclass

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tessera.lib.encoding import JSONResponse, js_number
from tessera.lib.errors import mark_error_code
from tessera.lib.rate_limit import RateLimitStore


@dataclass(frozen=True)
class Limit:
    name: str
    window_ms: int | float
    max: int | float
    pattern: re.Pattern[str]
    methods: frozenset[str] | None = None  # None: every method


def auth_limit(window_ms: int | float, max_hits: int | float) -> Limit:
    return Limit("auth", window_ms, max_hits, re.compile(r"^/api/v1/auth/(register|login)$"))


def generation_limit(window_ms: int | float, max_hits: int | float) -> Limit:
    # app.post paths in Express match case-insensitively.
    pattern = re.compile(r"^/api/v1/(stories/[^/]+/(analysis|market-read)|flashcards(/search)?)$", re.IGNORECASE)
    return Limit("generation", window_ms, max_hits, pattern, frozenset({"POST"}))


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, store: RateLimitStore, limits: list[Limit]) -> None:
        self.app = app
        self.store = store
        self.limits = limits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = self._match(scope) if scope["type"] == "http" else None
        if limit is None:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        count, ttl_ms = await self.store.hit(client[0] if client else "unknown", limit.window_ms)
        remaining = max(0, limit.max - count)
        maximum = js_number(float(limit.max))
        remaining_text = js_number(float(remaining))
        window_s = math.ceil(limit.window_ms / 1000)
        info = {
            "X-RateLimit-Limit": maximum,
            "X-RateLimit-Remaining": remaining_text,
            "X-RateLimit-Reset": str(math.ceil((time.time() * 1000 + ttl_ms) / 1000)),
            "RateLimit-Policy": f"{maximum};w={window_s}",
            "RateLimit": f"limit={maximum}, remaining={remaining_text}, reset={math.ceil(ttl_ms / 1000)}",
        }

        if count > limit.max:
            mark_error_code(scope, "rate_limited")
            response = JSONResponse(
                {"error": "Too many requests", "errorCode": "rate_limited"},
                status_code=429,
                headers={**info, "Retry-After": str(window_s)},
            )
            await response(scope, receive, send)
            return

        async def send_with_info(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in info.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_info)

    def _match(self, scope: Scope) -> Limit | None:
        path = scope["path"]  # the outer middleware already dropped a trailing slash
        for limit in self.limits:
            if limit.pattern.match(path) and (limit.methods is None or scope["method"] in limit.methods):
                return limit
        return None
