"""One Beat owner and durable, at-most-once delivery for the three worker pipelines (S01-23).

Each pipeline is a `Pipeline`: its queue, its two versioned tasks and the Redis key that stands in for BullMQ's `jobId` rule (it
refuses a job whose id exists). The key holds the Celery task id of the job that set it, so only that job can free it or move its
expiry: a late finish never frees the lock of a newer job. `JobQueue` is what the Admin trigger and a tick publish through;
`register_tasks` gives a worker the two tasks, and the run task owns the lock from claim to release around the domain work.
"""

import logging
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event, Thread
from typing import Any

import httpx
from celery import Celery
from celery.beat import Scheduler
from redis import Redis
from sqlalchemy import Engine, text

from tessera.celery_app import CLUSTERING_QUEUE, GRAPH_QUEUE, INGESTION_QUEUE
from tessera.db.guards import Refused
from tessera.generation.evidence import truncate_ms
from tessera.lib.list_query import is_uuid

BEAT_KEY = "tessera:beat:owner"
BEAT_TTL = 30
# The reference's worker is stopped most of the time, so a queued job can wait for days; its key must outlive that wait.
QUEUED_TTL_SECONDS = 7 * 24 * 3600
# Once a worker has the job, renewed every ten seconds. A killed worker's key expires; its Postgres receipt needs reconciling.
RUNNING_TTL_SECONDS = 3600


@dataclass(frozen=True)
class Pipeline:
    queue: str
    run_task: str
    tick_task: str
    lock_key: Callable[[Any], str]  # from the run task's payload; raising refuses the job before any receipt
    log: logging.Logger | None = None  # where `job.completed` and `job.failed` go; ingestion logs neither


def connector_lock_key(payload: Any) -> str:
    """BullMQ's `jobId: connectorId`: one run per connector at a time."""
    connector_id = payload.get("connectorId") if isinstance(payload, dict) else None
    if not connector_id or not is_uuid(str(connector_id)):
        raise ValueError("ingestion.run_connector.v1 job has a malformed connectorId")
    return f"tessera:ingestion:run:{connector_id}"


INGESTION = Pipeline(INGESTION_QUEUE, "ingestion.run_connector.v1", "ingestion.tick.v1", connector_lock_key)
# The whole corpus (the whole graph) is the subject, so the key is a constant (`CLUSTERING_RUN_JOB_ID`, `GRAPH_RUN_JOB_ID`). Its
# tick enqueues through the same lock, so a scheduled run and an Admin press on the hour cannot become two runs.
CLUSTERING = Pipeline(CLUSTERING_QUEUE, "clustering.run.v1", "clustering.tick.v1",
                      lambda _payload: "tessera:clustering:run:clustering-run", logging.getLogger("tessera.clustering"))
GRAPH = Pipeline(GRAPH_QUEUE, "graph.run.v1", "graph.tick.v1",
                 lambda _payload: "tessera:graph:run:graph-run", logging.getLogger("tessera.graph"))
PIPELINES = (INGESTION, CLUSTERING, GRAPH)

# KEYS[1] = key, ARGV[1] = owner, ARGV[2] = seconds. Both act only while the key still holds the caller's id.
_DELETE_IF_OWNER = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end return 0"
_EXPIRE_IF_OWNER = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('EXPIRE', KEYS[1], ARGV[2]) end return 0"


def renew(redis: Redis, key: str, owner: str, ttl: int) -> bool:
    return bool(redis.eval(_EXPIRE_IF_OWNER, 1, key, owner, ttl))


def release(redis: Redis, key: str, owner: str) -> None:
    redis.eval(_DELETE_IF_OWNER, 1, key, owner)


_UNKNOWN_PROVIDER: ContextVar[bool] = ContextVar("unknown_provider_outcome", default=False)


# A request that never left this process (no connection, no pool slot) cannot have been executed or billed.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def mark_provider_outcome_unknown(error: httpx.TransportError) -> None:
    """Any other transport failure may have followed a request the provider executed, so the delivery blocks until reconciled.
    Embedding calls don't come here: repeating one is harmless, and blocking on it stopped all clustering (2026-12-28)."""
    if not isinstance(error, _NEVER_SENT):
        _UNKNOWN_PROVIDER.set(True)


def broker_redis(redis_url: str) -> Redis:
    return Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=5)


def refuse_bullmq_schedules(redis: Redis) -> None:
    for pipeline in PIPELINES:
        if redis.zcard(f"bull:{pipeline.queue}:repeat"):
            raise Refused(f"BullMQ schedules remain on {pipeline.queue}; stop Node and rehearse the drain before starting Celery.")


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
        if not renew(self.redis, BEAT_KEY, self.owner, BEAT_TTL):
            raise Refused("Beat lost its Redis lease; stop this process before taking ownership again.")
        return super().tick(*args, **kwargs)

    def apply_entry(self, entry: Any, producer: Any = None) -> None:
        if not renew(self.redis, BEAT_KEY, self.owner, BEAT_TTL):
            raise Refused("Beat lost its Redis lease before publication.")
        # Cron has minute precision. The slot is also the delivery id, so a late duplicate cannot run twice.
        slot = self.app.now().replace(second=0, microsecond=0).isoformat()
        task_id = f"{entry.task}:{slot}"
        if self.redis.set(f"tessera:beat:slot:{task_id}", task_id, nx=True, ex=7 * 24 * 3600):
            self.app.send_task(entry.task, args=entry.args, kwargs=entry.kwargs, task_id=task_id, **entry.options)

    def close(self) -> None:
        if self.owns_lock:
            release(self.redis, BEAT_KEY, self.owner)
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

            def heartbeat_loop() -> None:
                while not stopped.wait(10):
                    try:
                        renew(redis, key, task_id, RUNNING_TTL_SECONDS)
                    except Exception:
                        # Postgres still fences the work. Never abandon a provider call with an unknown outcome.
                        logging.getLogger("tessera.jobs").exception("worker lease renewal failed")

            heartbeat = Thread(target=heartbeat_loop, daemon=True)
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
                release(redis, key, task_id)  # no receipt exists, so nothing may hold the key for its 7-day TTL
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


class JobQueue:
    """The only path a run happens by: the Admin trigger and the tick both publish here, and a worker is what executes."""

    def __init__(self, pipeline: Pipeline, celery: Celery, redis: Redis, engine: Engine) -> None:
        self.pipeline = pipeline
        self.celery = celery
        self.redis = redis
        self.engine = engine

    def enqueue_run(self, payload: dict[str, Any] | None = None) -> bool:
        """Persists a receipt, then publishes. False, publishing nothing, when the subject is queued, running or unresolved.
        A publish that raises leaves the receipt `unknown` and the key held: the broker may have taken it, so an operator reconciles."""
        p = self.pipeline
        return publish_delivery(
            self.engine, self.redis, p.lock_key(payload), str(uuid.uuid4()), QUEUED_TTL_SECONDS,
            lambda task_id: self.celery.send_task(p.run_task, args=[] if payload is None else [payload], queue=p.queue, task_id=task_id),
        )

    def enqueue_tick(self) -> str:
        """No lock, as in the reference: a tick only enqueues, and each run carries its own dedupe."""
        task_id = str(uuid.uuid4())
        self.celery.send_task(self.pipeline.tick_task, args=[], queue=self.pipeline.queue, task_id=task_id)
        return task_id


def enqueue_one_run(context: Any) -> bool:
    """The clustering and graph tick: it only enqueues, through the lock the Admin trigger takes."""
    return context.queue.enqueue_run()


def register_tasks(app: Celery, pipeline: Pipeline, context: Any, run: Callable[[Any, Any], Any],
                   tick: Callable[[Any], Any] = enqueue_one_run) -> None:
    """`context` carries `engine` and `queue` (a `JobQueue`). The engine opens no connection until the first job, so building it
    before the worker forks is safe. The tasks read the context off their own app, not from a closure: Celery serves the callable
    first registered under a name, so a closure would keep answering with a stale context when a second app is built in one process
    (the test suite builds several). The pipeline and its handlers are fixed per task name, so the closure may hold those."""
    app.worker_context = context  # type: ignore[attr-defined]

    @app.task(name=pipeline.run_task, bind=True)
    def run_v1(task: Any, payload: Any = None) -> None:
        context = task.app.worker_context
        key = pipeline.lock_key(payload)
        run_delivery(context.engine, context.queue.redis, key, task.request.id,
                     lambda: run_holding_lock(pipeline, context.queue.redis, key, task.request.id, lambda: run(context, payload)))

    @app.task(name=pipeline.tick_task, bind=True)
    def tick_v1(task: Any) -> None:
        context = task.app.worker_context
        run_delivery(context.engine, context.queue.redis, f"tessera:{pipeline.queue}:tick", task.request.id,
                     lambda: tick(context))


def run_holding_lock(pipeline: Pipeline, redis: Redis, key: str, task_id: str, work: Callable[[], Any]) -> Any:
    """From here a killed worker's key expires on its own; it frees the moment the job ends, so the next trigger can schedule one."""
    started = time.monotonic()
    try:
        renew(redis, key, task_id, RUNNING_TTL_SECONDS)
        result = work()
        if pipeline.log is not None:
            pipeline.log.info("job.completed", extra={"jobId": task_id, "jobName": pipeline.run_task, "durationMs": round((time.monotonic() - started) * 1000, 2)})
        return result
    except Exception as error:
        if pipeline.log is not None:
            pipeline.log.error("job.failed", extra={"jobId": task_id, "jobName": pipeline.run_task, "durationMs": round((time.monotonic() - started) * 1000, 2), "error": str(error)})
        raise
    finally:
        release(redis, key, task_id)
