"""The graph queue (`backend/src/graph/queue.ts`): the only path a pass happens by.

The Admin trigger and the schedule (S01-23) both end up here, and the worker is the only thing that executes. A pass rebuilds the
whole graph, so there is only ever one run to queue: its dedupe key is a constant (`GRAPH_RUN_JOB_ID` in the reference), held while a
run is queued or in flight. The schedule publishes the *tick*, which enqueues through the same lock, so a scheduled run and
an Admin press on the hour cannot become two runs (a scheduler firing the run task directly would skip the lock).
"""

import uuid

from celery import Celery
from redis import Redis

from tessera.celery_app import GRAPH_QUEUE
from tessera.lib import run_lock

RUN_TASK = "graph.run.v1"
TICK_TASK = "graph.tick.v1"
# `GRAPH_RUN_JOB_ID`: one key, however many presses.
LOCK_KEY = "tessera:graph:run:graph-run"
# Same reasoning as ingestion/queue.py: a queued job holds the id for as long as it waits (the reference's worker is often stopped),
# and a worker that has the job lets it expire on its own if the worker is killed.
QUEUED_TTL_SECONDS = 7 * 24 * 3600
# shortcut: a worker killed mid-pass leaves the key for this long. A pass is three reads of the annotation table and one rebuild
# (seconds on the preserved corpus, measured in the ticket's narrative), so an hour is a generous ceiling; heartbeat the key if the
# retained window grows until a pass outlasts it.
RUNNING_TTL_SECONDS = 3600


class GraphQueue:
    def __init__(self, celery: Celery, redis: Redis) -> None:
        self.celery = celery
        self.redis = redis

    def enqueue_run(self) -> bool:
        """Publishes the pass unless one is already queued or in flight (then False, and nothing is added)."""
        return run_lock.publish_once(
            self.redis, LOCK_KEY, QUEUED_TTL_SECONDS,
            lambda task_id: self.celery.send_task(RUN_TASK, args=[], queue=GRAPH_QUEUE, task_id=task_id),
        )

    def enqueue_tick(self) -> str:
        task_id = str(uuid.uuid4())
        self.celery.send_task(TICK_TASK, args=[], queue=GRAPH_QUEUE, task_id=task_id)
        return task_id

    def mark_running(self, task_id: str | None) -> None:
        run_lock.mark_running(self.redis, LOCK_KEY, task_id, RUNNING_TTL_SECONDS)

    def release(self, task_id: str | None = None) -> None:
        run_lock.release(self.redis, LOCK_KEY, task_id)
