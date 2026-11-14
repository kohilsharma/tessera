"""The worker side of the clustering queue: `runClusteringJob` in `backend/src/clustering/jobs.ts`.

Run it in its own process (`uv run tessera clustering-worker`, concurrency 1): the pass has its own queue so an hourly run is not
held behind a fleet of feeds. The tick (Beat publishes it, S01-23) only enqueues, through the same lock the Admin trigger uses.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any

from celery import Celery
from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from tessera.clustering.queue import LOCK_KEY, RUN_TASK, TICK_TASK, ClusteringQueue
from tessera.clustering.run import ClusteringDeps, run_clustering
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.jobs import run_delivery
from tessera.embeddings import create_embedding_provider
from tessera.lib.cache import Cache
from tessera.settings import Settings
from tessera.synthesis import SynthesisProvider, SynthesisRequest, create_synthesis_provider

log = logging.getLogger("tessera.clustering")


class DeferredNamer:
    """Naming is the one clustering step allowed to fail quietly, but *resolving* its provider sat outside that promise: an incomplete
    SYNTHESIS_* block threw before the run began and failed an otherwise deterministic pass. Deferring construction into the call puts
    a configuration error on the same path as an unanswerable provider: the Story keeps its medoid title and the run still records
    what it clustered."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def complete(self, request: SynthesisRequest) -> str:
        return create_synthesis_provider(self.settings).complete(request)


@dataclass
class WorkerContext:
    engine: Engine
    queue: ClusteringQueue
    settings: Settings
    cache: Cache | None = None
    namer: SynthesisProvider | None = None  # tests inject one; a worker builds the deferred namer on first use


def handle_run(context: WorkerContext, task_id: str | None = None) -> dict[str, Any]:
    """One pass. Neither provider is held: a key added to `.env` takes effect on the next run (the next naming call, for the namer)
    without restarting the worker, and ADR-0023's Mock fallback keeps an offline clone running the same code path. The lock frees the
    moment the job ends, so the next trigger can schedule a pass."""
    started = time.monotonic()
    try:
        context.queue.mark_running(task_id)
        settings = context.settings
        result = run_clustering(context.engine, ClusteringDeps(
            embedder=create_embedding_provider(settings), namer=context.namer or DeferredNamer(settings), cache=context.cache,
            similarity_threshold=settings.clustering_similarity_threshold, recency_window_hours=settings.clustering_recency_window_hours,
            embed_batch_size=settings.clustering_embed_batch_size,
        ))
        log.info("job.completed", extra={"jobId": task_id, "jobName": RUN_TASK, "durationMs": round((time.monotonic() - started) * 1000, 2)})
        return result
    except Exception as error:
        log.error("job.failed", extra={"jobId": task_id, "jobName": RUN_TASK, "durationMs": round((time.monotonic() - started) * 1000, 2), "error": str(error)})
        raise
    finally:
        context.queue.release(task_id)


def handle_tick(context: WorkerContext) -> bool:
    return context.queue.enqueue_run()


def register_tasks(app: Celery, context: WorkerContext) -> None:
    """As `ingestion.tasks.register_tasks`: the tasks read the context off their own app, not from a closure."""
    app.worker_context = context  # type: ignore[attr-defined]

    @app.task(name=RUN_TASK, bind=True)
    def run_v1(task: Any) -> None:
        context = task.app.worker_context
        run_delivery(context.engine, context.queue.redis, LOCK_KEY, task.request.id,
                     lambda: handle_run(context, task.request.id))

    @app.task(name=TICK_TASK, bind=True)
    def tick_v1(task: Any) -> None:
        context = task.app.worker_context
        run_delivery(context.engine, context.queue.redis, "tessera:clustering:tick", task.request.id,
                     lambda: handle_tick(context))


def build_worker_context(settings: Settings, celery: Celery) -> WorkerContext:
    url = to_sqlalchemy_url(settings.database_url)
    refuse_reference_database(url)
    engine = create_engine(url, pool_pre_ping=True)
    return WorkerContext(
        engine=engine,
        queue=ClusteringQueue(celery, Redis.from_url(settings.redis_url), engine),
        settings=settings,
        cache=Cache(Redis.from_url(settings.redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)),
    )
