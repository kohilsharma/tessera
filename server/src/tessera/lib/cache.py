"""Port of `backend/src/lib/cache.ts`: JSON values in Redis with a TTL per caller.

Redis is an optimization: every failure reads as a miss and every write failure is dropped, so the caller's
source of truth (Postgres) answers. Keys carry `KEY_PREFIX` so they can never collide with the reference's.
"""

import json
import math
from typing import Any

from redis import Redis

from tessera.lib.list_query import JS_WHITESPACE

KEY_PREFIX = "tessera-server:"


def ttl_from_env(raw: str, fallback: int) -> int:
    """`ttlFromEnv`: `Number(value)` finite and positive, floored; anything else is the fallback."""
    text = raw.strip(JS_WHITESPACE)
    try:
        # float() takes "1_000", which Number() refuses. shortcut: no 0x/0o/0b literals, which Number() accepts.
        configured = float(text) if text and "_" not in text else math.nan
    except ValueError:
        return fallback
    return math.floor(configured) if math.isfinite(configured) and configured > 0 else fallback


class Cache:
    def __init__(self, client: Redis | None) -> None:
        self.client = client

    def get(self, key: str) -> Any:
        if self.client is None:
            return None
        try:
            raw = self.client.get(KEY_PREFIX + key)
            return None if raw is None else json.loads(raw)
        except Exception:  # noqa: BLE001  any cache failure is a miss
            return None

    def set(self, key: str, value: Any, ttl: int) -> None:
        if self.client is None:
            return
        try:
            self.client.set(KEY_PREFIX + key, json.dumps(value), ex=ttl)
        except Exception:  # noqa: BLE001  callers continue with their source of truth
            pass

    def delete(self, key: str) -> None:
        if self.client is None:
            return
        try:
            self.client.delete(KEY_PREFIX + key)
        except Exception:  # noqa: BLE001  a stale value expires, and the next read still has a DB fallback
            pass
