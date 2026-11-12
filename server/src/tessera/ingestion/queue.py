"""The ingestion queue (`backend/src/ingestion/queue.ts`): the only path a connector runs by.

The Admin trigger (and, from S01-23, the schedule) publishes `ingestion.run_connector.v1` with `{"connectorId": ...}`; the worker
is the only thing that executes it. What the Admin surface reads afterwards is the `ingestion_runs` row, never the queue.

BullMQ refuses a job whose id already exists, which is what turns a second press mid-run into a no-op (`jobId: connectorId`).
Celery has no such rule, so the same guarantee is a Redis key owned here: set when the job is published, deleted when the task
ends (success, failure or a deleted connector). While it exists, publishing the same connector again does nothing.

The key's value is the Celery task id of the job that set it, so only that job can free it or move its expiry: a late finish
never frees the lock of a newer job. Like a BullMQ job id it holds for as long as the job waits (`QUEUED_TTL_SECONDS` is only a
backstop for a purged queue); once a worker takes the job the expiry drops to `RUNNING_TTL_SECONDS`.
"""

import uuid

from celery import Celery
from redis import Redis

from tessera.celery_app import INGESTION_QUEUE

RUN_CONNECTOR_TASK = "ingestion.run_connector.v1"
# The 15-minute heartbeat: fans out to the enabled connectors, then prunes the firehose. S01-23 schedules it; until then it is
# published by hand (`uv run tessera tick`).
TICK_TASK = "ingestion.tick.v1"
# The reference's worker is stopped most of the time, so a job can wait for days; the key must outlive that wait.
QUEUED_TTL_SECONDS = 7 * 24 * 3600
# shortcut: a worker killed mid-run never deletes the key, so the connector cannot be triggered again until this expires. An hour
# is several times the longest run (a feed read, or 20 paced page fetches); lower it, or heartbeat the key, if that proves too slow.
RUNNING_TTL_SECONDS = 3600

# Both act only while the key still holds the caller's task id (KEYS[1] = key, ARGV[1] = task id, ARGV[2] = seconds).
_DELETE_IF_OWNER = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end return 0"
_EXPIRE_IF_OWNER = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('EXPIRE', KEYS[1], ARGV[2]) end return 0"


def lock_key(connector_id: object) -> str:
    return f"tessera:ingestion:run:{connector_id}"


class IngestionQueue:
    def __init__(self, celery: Celery, redis: Redis) -> None:
        self.celery = celery
        self.redis = redis

    def enqueue_connector_run(self, connector_id: object) -> bool:
        """Publishes one run, unless this connector's is already queued or in flight (then False, and nothing is added)."""
        task_id = str(uuid.uuid4())
        if not self.redis.set(lock_key(connector_id), task_id, nx=True, ex=QUEUED_TTL_SECONDS):
            return False
        try:
            self.celery.send_task(RUN_CONNECTOR_TASK, args=[{"connectorId": str(connector_id)}], queue=INGESTION_QUEUE, task_id=task_id)
        except Exception:
            self.release(connector_id, task_id)  # nothing was queued, so nothing may hold the id
            raise
        return True

    def enqueue_tick(self) -> str:
        """Publishes one tick. No lock, as in the reference: it only fans out, and each run job carries its own dedupe."""
        task_id = str(uuid.uuid4())
        self.celery.send_task(TICK_TASK, args=[], queue=INGESTION_QUEUE, task_id=task_id)
        return task_id

    def mark_running(self, connector_id: object, task_id: str | None) -> None:
        """A worker has taken the job: from here a killed worker's key expires on its own."""
        if task_id is not None:
            self.redis.eval(_EXPIRE_IF_OWNER, 1, lock_key(connector_id), task_id, RUNNING_TTL_SECONDS)

    def release(self, connector_id: object, task_id: str | None = None) -> None:
        """Frees the id. With a task id, only if that job still owns it; without one (a direct call), unconditionally."""
        if task_id is None:
            self.redis.delete(lock_key(connector_id))
        else:
            self.redis.eval(_DELETE_IF_OWNER, 1, lock_key(connector_id), task_id)
