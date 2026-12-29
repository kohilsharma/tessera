"""The worker side of the ingestion pipeline (`tessera.jobs.INGESTION`): `runIngestionJob`'s run branch (`backend/src/ingestion/jobs.ts`).

The tick (`runIngestionJob`'s tick branch: fan out to the enabled connectors, then GDELT retention) is S01-20. Beat publishes it
on the quarter hour (S01-23); `uv run tessera tick` publishes one by hand.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from celery import Celery
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera import jobs
from tessera.ingestion.retention import prune_expired_gdelt_articles
from tessera.ingestion.run_connector import ConnectorRow, RunConnectorDeps, run_connector
from tessera.lib.cache import Cache

log = logging.getLogger("tessera.ingestion")


@dataclass
class WorkerContext:
    engine: Engine
    queue: jobs.JobQueue
    deps: RunConnectorDeps
    retention_window_days: int
    heartbeat_url: str = ""


def handle_run_connector(context: WorkerContext, payload: dict[str, Any]) -> None:
    """One job, its connectorId already checked by `jobs.connector_lock_key`. The same `run_connector` the reference's worker calls;
    there is no second implementation to drift."""
    with context.engine.connect() as conn:
        row = conn.execute(
            text('SELECT "id", "name", "kind", "endpoint", "feedProvidesFullText", "enabled" FROM "ingestion_connectors" WHERE "id" = :id'),
            {"id": uuid.UUID(str(payload["connectorId"]))},
        ).first()
    # Enqueued and then deleted, or disabled after it was enqueued: neither is a fault. There is nothing to run and
    # nothing to record (`run_connector` itself refuses a disabled one).
    if row is None:
        return
    run_connector(context.engine, ConnectorRow(*row), context.deps)


def enqueue_enabled_connectors(context: WorkerContext) -> int:
    """The scheduler's fan-out. Disabled connectors are filtered here *and* refused by `run_connector`: this one keeps the queue
    from filling with jobs that would do nothing, that one is the rule, and a connector disabled between the tick and the dequeue
    is why both exist."""
    with context.engine.connect() as conn:
        ids = [row.id for row in conn.execute(text('SELECT "id" FROM "ingestion_connectors" WHERE "enabled" = true'))]
    for connector_id in ids:
        context.queue.enqueue_run({"connectorId": str(connector_id)})
    return len(ids)


def handle_tick(context: WorkerContext) -> tuple[int, int | None]:
    """One tick: (connectors enqueued, Articles pruned or None if the prune skipped its turn). It enqueues and never runs a connector
    itself, or the fleet would run inside one job and the per-connector dedupe would stop deduplicating. Enqueued first, so a prune
    that raises cannot hold the fleet up: it fails the tick job, which the worker logs."""
    enqueued = enqueue_enabled_connectors(context)
    pruned = prune_expired_gdelt_articles(context.engine, context.retention_window_days)
    log.info("ingestion tick", extra={"enqueued": enqueued, "pruned": pruned})
    return enqueued, pruned


def register_tasks(app: Celery, context: WorkerContext) -> None:
    jobs.register_tasks(app, jobs.INGESTION, context, handle_run_connector, handle_tick)

    @app.task(name="heartbeat.ping.v1", bind=True)
    def heartbeat_ping_v1(task: Any) -> None:
        context = task.app.worker_context
        heartbeat_url = context.heartbeat_url
        if not heartbeat_url:
            return
        # A live worker answers pings even while open receipts block every connector, so ping only if jobs really get through.
        with context.engine.connect() as conn:
            if not conn.execute(text("""
                SELECT EXISTS (SELECT 1 FROM ingestion_runs WHERE status = 'succeeded' AND "completedAt" > now() - interval '1 hour')
                   AND NOT EXISTS (SELECT 1 FROM job_deliveries WHERE status IN ('queued', 'running', 'unknown') AND "startedAt" < now() - interval '1 hour')
                   AND (NOT EXISTS (SELECT 1 FROM clustering_runs WHERE status = 'failed' AND "completedAt" > now() - interval '3 hours')
                        OR EXISTS (SELECT 1 FROM clustering_runs WHERE status = 'succeeded' AND "completedAt" > now() - interval '3 hours'))
            """)).scalar_one():
                log.warning("heartbeat withheld: no ingestion run succeeded in the last hour, a job has been open for longer, "
                            "or clustering keeps failing")
                return
        # httpx's INFO request line contains the secret URL; quiet it for this call only, so fetch.py keeps its logs.
        httpx_log = logging.getLogger("httpx")
        level = httpx_log.level
        httpx_log.setLevel(logging.WARNING)
        try:
            httpx.get(heartbeat_url, timeout=10).raise_for_status()
        except Exception as error:
            log.warning("heartbeat ping failed: %s", type(error).__name__)
        finally:
            httpx_log.setLevel(level)


def build_worker_context(database_url: str, redis_url: str, celery: Celery, retention_window_days: int,
                         heartbeat_url: str = "") -> WorkerContext:
    url = to_sqlalchemy_url(database_url)
    refuse_reference_database(url)
    redis = Redis.from_url(redis_url)
    engine = create_engine(url, pool_pre_ping=True)
    return WorkerContext(
        engine=engine,
        queue=jobs.JobQueue(jobs.INGESTION, celery, redis, engine),
        deps=RunConnectorDeps(cache=Cache(Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5))),
        retention_window_days=retention_window_days,
        heartbeat_url=heartbeat_url,
    )
