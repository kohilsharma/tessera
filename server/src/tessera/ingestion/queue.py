"""The ingestion queue (`backend/src/ingestion/queue.ts`): the only path a connector runs by.

The Admin trigger (and Beat's tick, S01-23) publishes `ingestion.run_connector.v1` with `{"connectorId": ...}`; the worker
is the only thing that executes it. What the Admin surface reads afterwards is the `ingestion_runs` row, never the queue.

BullMQ refuses a job whose id already exists, which is what turns a second press mid-run into a no-op (`jobId: connectorId`).
Celery has no such rule, so the same guarantee is a Redis key owned here: set when the job is published, deleted when the task
ends (success, failure or a deleted connector). While it exists, publishing the same connector again does nothing.

The key's value is the Celery task id of the job that set it, so only that job can free it or move its expiry: a late finish
never frees the lock of a newer job. Like a BullMQ job id it holds for as long as the job waits (`QUEUED_TTL_SECONDS` is only a
backstop for a purged queue); once a worker takes the job the expiry drops to `RUNNING_TTL_SECONDS` and renews. Durable queued/running receipts survive Redis loss.
"""

import uuid

from celery import Celery
from redis import Redis
from sqlalchemy import Engine

from tessera.celery_app import INGESTION_QUEUE
from tessera.jobs import publish_once
from tessera.lib import run_lock

RUN_CONNECTOR_TASK = "ingestion.run_connector.v1"
# The 15-minute Beat heartbeat: fans out enabled connectors, then prunes the firehose.
TICK_TASK = "ingestion.tick.v1"
# The reference's worker is stopped most of the time, so a job can wait for days; the key must outlive that wait.
QUEUED_TTL_SECONDS = 7 * 24 * 3600
# Renewed during execution. A killed worker also leaves a Postgres receipt that requires operator reconciliation.
RUNNING_TTL_SECONDS = 3600


def lock_key(connector_id: object) -> str:
    return f"tessera:ingestion:run:{connector_id}"


class IngestionQueue:
    def __init__(self, celery: Celery, redis: Redis, engine: Engine) -> None:
        self.celery = celery
        self.redis = redis
        self.engine = engine

    def enqueue_connector_run(self, connector_id: object) -> bool:
        """Publishes one run, unless this connector's is already queued or in flight (then False, and nothing is added)."""
        return publish_once(
            self.engine, self.redis, lock_key(connector_id), QUEUED_TTL_SECONDS,
            lambda task_id: self.celery.send_task(
                RUN_CONNECTOR_TASK, args=[{"connectorId": str(connector_id)}], queue=INGESTION_QUEUE, task_id=task_id
            )
        )

    def enqueue_tick(self) -> str:
        """Publishes one tick. No lock, as in the reference: it only fans out, and each run job carries its own dedupe."""
        task_id = str(uuid.uuid4())
        self.celery.send_task(TICK_TASK, args=[], queue=INGESTION_QUEUE, task_id=task_id)
        return task_id

    def mark_running(self, connector_id: object, task_id: str | None) -> None:
        run_lock.mark_running(self.redis, lock_key(connector_id), task_id, RUNNING_TTL_SECONDS)

    def release(self, connector_id: object, task_id: str | None = None) -> None:
        run_lock.release(self.redis, lock_key(connector_id), task_id)
