"""Fixed-window counting on a real Redis (the reference used Redis through rate-limit-redis)."""

import time

import pytest
import redis.asyncio as aioredis

from tessera.lib.rate_limit import RedisStore

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(redis_url):
    conn = aioredis.from_url(redis_url)
    await conn.flushdb()
    yield conn
    await conn.aclose()


async def test_hits_count_up_and_the_window_starts_at_the_first_hit(client):
    store = RedisStore(client)
    count, ttl = await store.hit("k", 60_000)
    assert count == 1
    assert 59_000 < ttl <= 60_000
    count, _ = await store.hit("k", 60_000)
    assert count == 2


async def test_keys_are_independent(client):
    store = RedisStore(client)
    await store.hit("a", 60_000)
    count, _ = await store.hit("b", 60_000)
    assert count == 1


async def test_the_window_resets_after_it_expires(client):
    store = RedisStore(client)
    await store.hit("k", 150)
    await store.hit("k", 150)
    time.sleep(0.3)
    count, _ = await store.hit("k", 150)
    assert count == 1


async def test_a_key_left_without_expiry_is_given_one(client):
    await client.set("tessera:rate-limit:k", 5)
    store = RedisStore(client)
    count, ttl = await store.hit("k", 60_000)
    assert count == 6
    assert 0 < ttl <= 60_000
