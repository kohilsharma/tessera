"""One Beat owner and durable, at-most-once delivery for the three worker pipelines (S01-23)."""

import logging
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from threading import Event, Thread
from typing import Any

import httpx
from celery.beat import Scheduler
from redis import Redis
from sqlalchemy import Engine, text

from tessera.db.guards import Refused
from tessera.lib import run_lock
from tessera.generation.evidence import truncate_ms

BEAT_KEY = "tessera:beat:owner"
BEAT_TTL = 30
PIPELINES = ("ingestion", "clustering", "graph")
_UNKNOWN_PROVIDER: ContextVar[bool] = ContextVar("unknown_provider_outcome", default=False)


# A request that never left this process (no connection, no pool slot) cannot have been executed or billed.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def mark_provider_outcome_unknown(error: httpx.TransportError) -> None:
    """Any other transport failure may have followed a request the provider executed, so the delivery blocks until reconciled."""
    if not isinstance(error, _NEVER_SENT):
        _UNKNOWN_PROVIDER.set(True)


def broker_redis(redis_url: str) -> Redis:
    return Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=5)


def refuse_bullmq_schedules(redis: Redis) -> None:
    for queue in PIPELINES:
        if redis.zcard(f"bull:{queue}:repeat"):
            raise Refused(f"BullMQ schedules remain on {queue}; stop Node and rehearse the drain before starting Celery.")


class BeatScheduler(Scheduler):
    """A renewable Redis lease fences publication; deterministic slot ids survive Beat restarts."""

    max_interval = 5

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Celery builds a lazy scheduler just to display its info. It must not take ownership.
        lazy = kwargs.get("lazy", False)
        super().__init__(*args, **kwargs)
        self.redis = broker_redis(self.app.conf.broker_url)
        self.owner = str(uuid.uuid4())
        self.owns_lock = False
        if not lazy:
            refuse_bullmq_schedules(self.redis)
            if not self.redis.set(BEAT_KEY, self.owner, nx=True, ex=BEAT_TTL):
                raise Refused("Another Beat owns the schedules.")
            self.owns_lock = True

    def tick(self, *args: Any, **kwargs: Any) -> float:
        if not run_lock.renew(self.redis, BEAT_KEY, self.owner, BEAT_TTL):
            raise Refused("Beat lost its Redis lease; stop this process before taking ownership again.")
        return super().tick(*args, **kwargs)

    def apply_entry(self, entry: Any, producer: Any = None) -> None:
        if not run_lock.renew(self.redis, BEAT_KEY, self.owner, BEAT_TTL):
            raise Refused("Beat lost its Redis lease before publication.")
        # Cron has minute precision. The slot is also the delivery id, so a late duplicate cannot run twice.
        slot = self.app.now().replace(second=0, microsecond=0).isoformat()
        task_id = f"{entry.task}:{slot}"
        if self.redis.set(f"tessera:beat:slot:{task_id}", task_id, nx=True, ex=7 * 24 * 3600):
            self.app.send_task(entry.task, args=entry.args, kwargs=entry.kwargs, task_id=task_id, **entry.options)

    def close(self) -> None:
        if self.owns_lock:
            run_lock.release(self.redis, BEAT_KEY, self.owner)
            self.owns_lock = False
        self.redis.close()


def run_delivery(engine: Engine, redis: Redis, key: str, task_id: str, work: Callable[[], Any]) -> Any:
    """Claim before calling providers or writing domain rows. A crash stays unresolved; it is never blindly retried.

    The session advisory lock outlives Redis loss and frees on worker death. An unresolved receipt blocks a new task for
    the same subject until an operator reconciles the partial writes and any unknown provider outcome.
    """
    with engine.connect() as conn:
        # Wait for a publisher to commit and release its lock before claiming the message it just sent.
        conn.execute(text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), {"key": key})
        conn.commit()
        try:
            claimed = conn.execute(text(
                'UPDATE job_deliveries SET status = \'running\', "startedAt" = :started '
                'WHERE "taskId" = :task AND subject = :subject AND status = \'queued\' RETURNING "taskId"'
            ), {"task": task_id, "subject": key, "started": truncate_ms(datetime.now(UTC))}).scalar_one_or_none()
            if claimed is None:
                claimed = conn.execute(text(
                    'INSERT INTO job_deliveries ("taskId", subject, status, "startedAt") '
                    "SELECT :task, :subject, 'running', :started WHERE NOT EXISTS "
                    "(SELECT 1 FROM job_deliveries WHERE subject = :subject AND status IN ('queued', 'running', 'unknown')) "
                    'ON CONFLICT ("taskId") DO NOTHING RETURNING "taskId"'
                ), {"task": task_id, "subject": key, "started": truncate_ms(datetime.now(UTC))}).scalar_one_or_none()
            conn.commit()

            if claimed is None:
                logging.getLogger("tessera.jobs").warning("delivery skipped: duplicate or unresolved subject", extra={"jobId": task_id, "subject": key})
                return None
            stopped = Event()

            def renew() -> None:
                while not stopped.wait(10):
                    try:
                        run_lock.renew(redis, key, task_id, 3600)
                    except Exception:
                        # Postgres still fences the work. Never abandon a provider call with an unknown outcome.
                        logging.getLogger("tessera.jobs").exception("worker lease renewal failed")

            heartbeat = Thread(target=renew, daemon=True)
            heartbeat.start()
            status = "completed"
            provider_token = _UNKNOWN_PROVIDER.set(False)
            try:
                return work()
            except BaseException:
                status = "failed"
                raise
            finally:
                stopped.set()
                heartbeat.join()
                if _UNKNOWN_PROVIDER.get():
                    status = "unknown"
                _UNKNOWN_PROVIDER.reset(provider_token)
                conn.execute(text('UPDATE job_deliveries SET status = :status, "completedAt" = :at WHERE "taskId" = :task'),
                             {"status": status, "at": truncate_ms(datetime.now(UTC)), "task": task_id})
                conn.commit()
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": key})
            conn.commit()

def publish_once(engine: Engine, redis: Redis, key: str, queued_ttl: int, publish: Callable[[str], None]) -> bool:
    """Persists a receipt, then `publish(task_id)`s. False, publishing nothing, when the subject is queued, running or unresolved.
    A publish that raises leaves the receipt `unknown` and the key held: the broker may have taken it, so an operator reconciles."""
    return publish_delivery(engine, redis, key, str(uuid.uuid4()), queued_ttl, publish)


def publish_delivery(engine: Engine, redis: Redis, key: str, task_id: str, ttl: int, publish: Callable[[str], None]) -> bool:
    """Persist before publication. An uncertain broker write stays blocked for reconciliation, even after Redis loss."""
    with engine.connect() as conn:
        locked = conn.execute(text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), {"key": key}).scalar_one()
        conn.commit()
        if not locked:
            return False
        try:
            if conn.execute(text("SELECT EXISTS(SELECT 1 FROM job_deliveries WHERE subject = :key "
                                 "AND status IN ('queued', 'running', 'unknown'))"), {"key": key}).scalar_one():
                return False
            if not redis.set(key, task_id, nx=True, ex=ttl):
                return False
            try:
                conn.execute(text('INSERT INTO job_deliveries ("taskId", subject, status, "startedAt") '
                                  "VALUES (:task, :key, 'queued', :at)"),
                             {"task": task_id, "key": key, "at": truncate_ms(datetime.now(UTC))})
                conn.commit()
            except BaseException:
                conn.rollback()
                run_lock.release(redis, key, task_id)  # no receipt exists, so nothing may hold the key for its 7-day TTL
                raise
            try:
                publish(task_id)
            except Exception:
                conn.execute(text('UPDATE job_deliveries SET status = \'unknown\' WHERE "taskId" = :task'), {"task": task_id})
                conn.commit()
                raise
            return True
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": key})
            conn.commit()
