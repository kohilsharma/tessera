"""The worker side of the ingestion queue: `runIngestionJob`'s run branch (`backend/src/ingestion/jobs.ts`).

The tick (fan-out to enabled connectors, GDELT retention) arrives with S01-20 and the schedule with S01-23.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from celery import Celery
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.ingestion.queue import RUN_CONNECTOR_TASK, IngestionQueue
from tessera.ingestion.run_connector import ConnectorRow, RunConnectorDeps, run_connector
from tessera.lib.cache import Cache
from tessera.lib.list_query import is_uuid

log = logging.getLogger("tessera.ingestion")


@dataclass
class WorkerContext:
    engine: Engine
    queue: IngestionQueue
    deps: RunConnectorDeps


def handle_run_connector(context: WorkerContext, payload: dict[str, Any]) -> None:
    """One job. The same `run_connector` the reference's worker calls; there is no second implementation to drift."""
    connector_id = payload.get("connectorId") if isinstance(payload, dict) else None
    if not connector_id:
        raise ValueError(f"{RUN_CONNECTOR_TASK} job has no connectorId")
    try:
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
        context.queue.release(connector_id)


def register_tasks(app: Celery, context: Callable[[], WorkerContext]) -> None:
    """`context` is called inside the task, so the engine is built in the worker process that runs it and not before the fork."""

    @app.task(name=RUN_CONNECTOR_TASK)
    def run_connector_v1(payload: dict[str, Any]) -> None:
        handle_run_connector(context(), payload)


def build_worker_context(database_url: str, redis_url: str, celery: Celery) -> WorkerContext:
    from redis import Redis

    url = to_sqlalchemy_url(database_url)
    refuse_reference_database(url)
    redis = Redis.from_url(redis_url)
    return WorkerContext(
        engine=create_engine(url, pool_pre_ping=True),
        queue=IngestionQueue(celery, redis),
        deps=RunConnectorDeps(cache=Cache(Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5))),
    )
