"""The ingestion queue (`backend/src/ingestion/queue.ts`): the only path a connector runs by.

The Admin trigger (and, from S01-23, the schedule) publishes `ingestion.run_connector.v1` with `{"connectorId": ...}`; the worker
is the only thing that executes it. What the Admin surface reads afterwards is the `ingestion_runs` row, never the queue.

BullMQ refuses a job whose id already exists, which is what turns a second press mid-run into a no-op (`jobId: connectorId`).
Celery has no such rule, so the same guarantee is a Redis key owned here: set when the job is published, deleted when the task
ends (success, failure or a deleted connector). While it exists, publishing the same connector again does nothing.
"""

from celery import Celery
from redis import Redis

from tessera.celery_app import INGESTION_QUEUE

RUN_CONNECTOR_TASK = "ingestion.run_connector.v1"
# shortcut: a worker killed mid-run never deletes the key, so the connector cannot be triggered again until this expires. An hour
# is several times the longest run (a feed read, or 20 paced page fetches); lower it, or heartbeat the key, if that proves too slow.
LOCK_TTL_SECONDS = 3600


def lock_key(connector_id: object) -> str:
    return f"tessera:ingestion:run:{connector_id}"


class IngestionQueue:
    def __init__(self, celery: Celery, redis: Redis) -> None:
        self.celery = celery
        self.redis = redis

    def enqueue_connector_run(self, connector_id: object) -> bool:
        """Publishes one run, unless this connector's is already queued or in flight (then False, and nothing is added)."""
        if not self.redis.set(lock_key(connector_id), "1", nx=True, ex=LOCK_TTL_SECONDS):
            return False
        try:
            self.celery.send_task(RUN_CONNECTOR_TASK, args=[{"connectorId": str(connector_id)}], queue=INGESTION_QUEUE)
        except Exception:
            self.redis.delete(lock_key(connector_id))  # nothing was queued, so nothing may hold the id
            raise
        return True

    def release(self, connector_id: object) -> None:
        self.redis.delete(lock_key(connector_id))
