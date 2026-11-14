"""The worker side of the graph queue: `runGraphJob` in `backend/src/graph/jobs.ts`.

Run it in its own process (`uv run tessera graph-worker`, concurrency 1): a pass over the whole annotation set has its own queue so it
is not held behind a fleet of feeds or an embedding pass. The tick (Beat publishes it, S01-23) only enqueues, through the same lock the
Admin trigger uses. Resolution reads annotations that are already staged and needs no provider, so nothing is injected.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any

from celery import Celery
from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.jobs import run_delivery
from tessera.graph.queue import LOCK_KEY, RUN_TASK, TICK_TASK, GraphQueue
from tessera.graph.resolution import run_entity_resolution
from tessera.settings import Settings

log = logging.getLogger("tessera.graph")


@dataclass
class WorkerContext:
    engine: Engine
    queue: GraphQueue
    settings: Settings


def handle_run(context: WorkerContext, task_id: str | None = None) -> dict[str, Any]:
    """One pass. The lock frees the moment the job ends, so the next trigger can schedule a pass."""
    started = time.monotonic()
    try:
        context.queue.mark_running(task_id)
        run = run_entity_resolution(context.engine, context.settings)
        log.info("job.completed", extra={"jobId": task_id, "jobName": RUN_TASK, "durationMs": round((time.monotonic() - started) * 1000, 2)})
        return run
    except Exception as error:
        log.error("job.failed", extra={"jobId": task_id, "jobName": RUN_TASK, "durationMs": round((time.monotonic() - started) * 1000, 2), "error": str(error)})
        raise
    finally:
        context.queue.release(task_id)


def handle_tick(context: WorkerContext) -> bool:
    return context.queue.enqueue_run()


def register_tasks(app: Celery, context: WorkerContext) -> None:
    """As `clustering.tasks.register_tasks`: the tasks read the context off their own app, not from a closure."""
    app.worker_context = context  # type: ignore[attr-defined]

    @app.task(name=RUN_TASK, bind=True)
    def run_v1(task: Any) -> None:
        context = task.app.worker_context
        run_delivery(context.engine, context.queue.redis, LOCK_KEY, task.request.id,
                     lambda: handle_run(context, task.request.id))

    @app.task(name=TICK_TASK, bind=True)
    def tick_v1(task: Any) -> None:
        context = task.app.worker_context
        run_delivery(context.engine, context.queue.redis, "tessera:graph:tick", task.request.id,
                     lambda: handle_tick(context))


def build_worker_context(settings: Settings, celery: Celery) -> WorkerContext:
    url = to_sqlalchemy_url(settings.database_url)
    refuse_reference_database(url)
    engine = create_engine(url, pool_pre_ping=True)
    return WorkerContext(engine=engine, queue=GraphQueue(celery, Redis.from_url(settings.redis_url), engine), settings=settings)
