"""The worker side of the graph pipeline (`tessera.jobs.GRAPH`): `runGraphJob` in `backend/src/graph/jobs.ts`.

Run it in its own process (`uv run tessera graph-worker`, concurrency 1): a pass over the whole annotation set has its own queue so it
is not held behind a fleet of feeds or an embedding pass. The tick (Beat publishes it, S01-23) only enqueues, through the same lock the
Admin trigger uses. Resolution reads annotations that are already staged and needs no provider, so nothing is injected.
"""

from dataclasses import dataclass
from typing import Any

from celery import Celery
from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from tessera import jobs
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.graph.resolution import run_entity_resolution
from tessera.settings import Settings


@dataclass
class WorkerContext:
    engine: Engine
    queue: jobs.JobQueue
    settings: Settings


def handle_run(context: WorkerContext, _payload: None = None) -> dict[str, Any]:
    return run_entity_resolution(context.engine, context.settings)


def register_tasks(app: Celery, context: WorkerContext) -> None:
    jobs.register_tasks(app, jobs.GRAPH, context, handle_run)


def build_worker_context(settings: Settings, celery: Celery) -> WorkerContext:
    url = to_sqlalchemy_url(settings.database_url)
    refuse_reference_database(url)
    engine = create_engine(url, pool_pre_ping=True)
    return WorkerContext(engine=engine, queue=jobs.JobQueue(jobs.GRAPH, celery, Redis.from_url(settings.redis_url), engine), settings=settings)
