"""The "one run at a time" lock both queues share, standing in for BullMQ's `jobId` rule (it refuses a job whose id exists).

A Redis key holds the Celery task id of the job that set it, so only that job can free it or move its expiry: a late finish never
frees the lock of a newer job. Callers choose the key and the two TTLs (`ingestion/queue.py` explains why they differ).
"""

import uuid
from collections.abc import Callable

from redis import Redis
from sqlalchemy import Engine

# KEYS[1] = key, ARGV[1] = task id, ARGV[2] = seconds. Both act only while the key still holds the caller's task id.
_DELETE_IF_OWNER = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end return 0"
_EXPIRE_IF_OWNER = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('EXPIRE', KEYS[1], ARGV[2]) end return 0"


def publish_once(redis: Redis, key: str, queued_ttl: int, publish: Callable[[str], None], engine: Engine | None = None) -> bool:
    """Takes the lock, then `publish(task_id)`s. False, publishing nothing, when the key is held. A failed publish frees it again."""
    task_id = str(uuid.uuid4())
    if engine is not None:
        from tessera.jobs import publish_delivery
        return publish_delivery(engine, redis, key, task_id, queued_ttl, publish)
    if not redis.set(key, task_id, nx=True, ex=queued_ttl):
        return False
    try:
        publish(task_id)
    except Exception:
        release(redis, key, task_id)  # nothing was queued, so nothing may hold the id
        raise
    return True


def mark_running(redis: Redis, key: str, task_id: str | None, running_ttl: int) -> None:
    """A worker has taken the job: from here a killed worker's key expires on its own."""
    if task_id is not None:
        redis.eval(_EXPIRE_IF_OWNER, 1, key, task_id, running_ttl)


def renew(redis: Redis, key: str, owner: str, ttl: int) -> bool:
    return bool(redis.eval(_EXPIRE_IF_OWNER, 1, key, owner, ttl))


def release(redis: Redis, key: str, task_id: str | None = None) -> None:
    """Frees the key. With a task id, only if that job still owns it; without one (a direct call), unconditionally."""
    if task_id is None:
        redis.delete(key)
    else:
        redis.eval(_DELETE_IF_OWNER, 1, key, task_id)

