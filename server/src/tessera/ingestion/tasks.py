"""The worker side of the ingestion queue: `runIngestionJob`'s run branch (`backend/src/ingestion/jobs.ts`).

The tick (`runIngestionJob`'s tick branch: fan out to the enabled connectors, then GDELT retention) is S01-20. Beat publishes it
on the quarter hour (S01-23); `uv run tessera tick` publishes one by hand.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from celery import Celery
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.jobs import run_delivery
from tessera.ingestion.queue import RUN_CONNECTOR_TASK, TICK_TASK, IngestionQueue, lock_key
from tessera.ingestion.retention import prune_expired_gdelt_articles
from tessera.ingestion.run_connector import ConnectorRow, RunConnectorDeps, run_connector
from tessera.lib.cache import Cache
from tessera.lib.list_query import is_uuid

log = logging.getLogger("tessera.ingestion")


@dataclass
class WorkerContext:
    engine: Engine
    queue: IngestionQueue
    deps: RunConnectorDeps


def handle_run_connector(context: WorkerContext, payload: dict[str, Any], task_id: str | None = None) -> None:
    """One job. The same `run_connector` the reference's worker calls; there is no second implementation to drift."""
    connector_id = payload.get("connectorId") if isinstance(payload, dict) else None
    if not connector_id:
        raise ValueError(f"{RUN_CONNECTOR_TASK} job has no connectorId")
    try:
        context.queue.mark_running(connector_id, task_id)
        if not is_uuid(str(connector_id)):
            raise ValueError(f"{RUN_CONNECTOR_TASK} job has a malformed connectorId")
        with context.engine.connect() as conn:
            row = conn.execute(
                text('SELECT "id", "name", "kind", "endpoint", "feedProvidesFullText", "enabled" FROM "ingestion_connectors" WHERE "id" = :id'),
                {"id": uuid.UUID(str(connector_id))},
            ).first()
        # Enqueued and then deleted, or disabled after it was enqueued: neither is a fault. There is nothing to run and
        # nothing to record (`run_connector` itself refuses a disabled one).
        if row is None:
            return
        run_connector(context.engine, ConnectorRow(*row), context.deps)
    finally:
        # The id frees the moment the job ends, so the next trigger (or tick) can schedule the connector again.
        context.queue.release(connector_id, task_id)


def enqueue_enabled_connectors(context: WorkerContext) -> int:
    """The scheduler's fan-out. Disabled connectors are filtered here *and* refused by `run_connector`: this one keeps the queue
    from filling with jobs that would do nothing, that one is the rule, and a connector disabled between the tick and the dequeue
    is why both exist."""
    with context.engine.connect() as conn:
        ids = [row.id for row in conn.execute(text('SELECT "id" FROM "ingestion_connectors" WHERE "enabled" = true'))]
    for connector_id in ids:
        context.queue.enqueue_connector_run(connector_id)
    return len(ids)


def handle_tick(context: WorkerContext) -> tuple[int, int]:
    """One tick: (connectors enqueued, Articles pruned). It enqueues and never runs a connector itself, or the fleet would run
    inside one job and the per-connector dedupe would stop deduplicating. Enqueued first, so a prune that raises cannot hold the
    fleet up: it fails the tick job, which the worker logs."""
    enqueued = enqueue_enabled_connectors(context)
    pruned = prune_expired_gdelt_articles(context.engine)
    log.info("ingestion tick", extra={"enqueued": enqueued, "pruned": pruned})
    return enqueued, pruned


def register_tasks(app: Celery, context: WorkerContext) -> None:
    """The engine opens no connection until the first job, so building it before the worker forks is safe. The tasks read the
    context off their own app, not from a closure: Celery serves the callable first registered under a name, so a closure would
    keep answering with a stale context when a second app is built in one process (the test suite builds several)."""
    app.worker_context = context  # type: ignore[attr-defined]

    @app.task(name=RUN_CONNECTOR_TASK, bind=True)
    def run_connector_v1(task: Any, payload: dict[str, Any]) -> None:
        context = task.app.worker_context
        connector_id = payload.get("connectorId") if isinstance(payload, dict) else None
        if not connector_id or not is_uuid(str(connector_id)):
            raise ValueError(f"{RUN_CONNECTOR_TASK} job has a malformed connectorId")
        run_delivery(context.engine, context.queue.redis, lock_key(connector_id), task.request.id,
                     lambda: handle_run_connector(context, payload, task.request.id))

    @app.task(name=TICK_TASK, bind=True)
    def tick_v1(task: Any) -> None:
        context = task.app.worker_context
        run_delivery(context.engine, context.queue.redis, "tessera:ingestion:tick", task.request.id,
                     lambda: handle_tick(context))


def build_worker_context(database_url: str, redis_url: str, celery: Celery) -> WorkerContext:
    url = to_sqlalchemy_url(database_url)
    refuse_reference_database(url)
    redis = Redis.from_url(redis_url)
    engine = create_engine(url, pool_pre_ping=True)
    return WorkerContext(
        engine=engine,
        queue=IngestionQueue(celery, redis, engine),
        deps=RunConnectorDeps(cache=Cache(Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5))),
    )
