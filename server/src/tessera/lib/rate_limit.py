"""Fixed-window rate limiting on Redis, replacing express-rate-limit + rate-limit-redis.

A window opens at the first hit on a key and lasts `window_ms`; the count that passes `max` is
refused until it closes. The reference's auth and generation stores share a key per client address.
"""

from typing import Protocol

from redis.asyncio import Redis

# INCR, then give the key its expiry on the first hit (or if it somehow has none), all atomically.
_HIT = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('PTTL', KEYS[1])
if count == 1 or ttl < 0 then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {count, ttl}
"""

KEY_PREFIX = "tessera:rate-limit:"


class RateLimitStore(Protocol):
    async def hit(self, key: str, window_ms: int | float) -> tuple[int, int]:
        """Count one hit; return (hits in the window, milliseconds until it closes)."""
        ...


class RedisStore:
    def __init__(self, client: Redis) -> None:
        self._script = client.register_script(_HIT)

    async def hit(self, key: str, window_ms: int | float) -> tuple[int, int]:
        count, ttl = await self._script(keys=[KEY_PREFIX + key], args=[window_ms])
        return int(count), int(ttl)
