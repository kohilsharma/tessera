"""The graph queue and its Celery worker (S01-22, #141), against real Redis and Postgres.

Ports of the worker and trigger groups of `backend/tests/entityResolution.test.ts` ("the graph job", "POST /graph/resolution-runs"),
with BullMQ's constant `jobId` becoming one Redis key. The enqueue is the real path (`send_task` onto a Redis broker), so a second
press that added a second message would show up as a second entry in the `graph` list. The dedupe cases every pipeline shares are
in `test_jobs.py`."""

import threading

import pytest
import redis
from celery.contrib.testing.worker import start_worker

from tessera.celery_app import GRAPH_QUEUE, make_celery_app
from tessera.graph.tasks import WorkerContext, register_tasks
from tessera.jobs import GRAPH, JobQueue
from tessera.settings import Settings
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import admin, call  # noqa: F401
from tests.test_entity_resolution import FLOOR, Graph

LOCK_KEY = "tessera:graph:run:graph-run"


@pytest.fixture
def r(redis_url):
    client = redis.from_url(redis_url)
    client.flushdb()
    return client


@pytest.fixture
def queue(h, redis_url, r):  # noqa: F811
    return JobQueue(GRAPH, make_celery_app(redis_url), r, h._engine)


def queued(r) -> int:
    return r.llen(GRAPH_QUEUE)


def context(h, redis_url, queue):  # noqa: F811
    config = Settings(database_url="postgresql://unused", redis_url=redis_url, _env_file=None)
    return WorkerContext(engine=h._engine, queue=queue, settings=config)


def deliver(h, redis_url, queue, r):  # noqa: F811
    """The queued run, executed by its registered task as a worker would: receipt claim, lock held, then the pass."""
    register_tasks(queue.celery, context(h, redis_url, queue))
    queue.celery.tasks[GRAPH.run_task].apply(task_id=r.get(LOCK_KEY).decode(), throw=True)


def test_the_run_job_resolves_records_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    g = Graph(h)
    g.co_mention(g.publisher("job.example"), ["Ada Lovelace", "Grace Hopper"], FLOOR)
    queue.enqueue_run()
    deliver(h, redis_url, queue, r)
    assert h.sql('SELECT status, promoted, "edgesBuilt" FROM entity_resolution_runs') == [("succeeded", 2, 1)]
    assert r.exists(LOCK_KEY) == 0


def test_a_job_that_raises_still_frees_the_lock(h, redis_url, queue, r, monkeypatch):  # noqa: F811
    queue.enqueue_run()

    def refuse(*_args):
        raise RuntimeError("engine gone")

    monkeypatch.setattr("tessera.graph.tasks.run_entity_resolution", refuse)
    with pytest.raises(RuntimeError, match="engine gone"):
        deliver(h, redis_url, queue, r)
    assert r.exists(LOCK_KEY) == 0
    assert h.sql("SELECT status FROM job_deliveries") == [("failed",)]


def test_the_trigger_accepts_and_enqueues_and_a_second_press_adds_no_run(admin, h, r):  # noqa: F811
    g = Graph(h)
    g.co_mention(g.publisher("trigger.example"), ["Ada Lovelace", "Grace Hopper"], FLOOR)
    assert call(admin, "POST", "/graph/resolution-runs").status_code == 202
    assert call(admin, "POST", "/graph/resolution-runs").json() == {"status": "accepted"}
    assert queued(r) == 1
    assert g.entities() == []  # the request resolves nothing: the worker is what executes the pass
    assert h.sql("SELECT count(*) FROM entity_resolution_runs")[0][0] == 0


def test_a_real_worker_runs_the_tick_then_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    g = Graph(h)
    g.co_mention(g.publisher("worker.example"), ["Ada Lovelace", "Grace Hopper"], FLOOR)
    celery = make_celery_app(redis_url)
    register_tasks(celery, context(h, redis_url, JobQueue(GRAPH, celery, r, h._engine)))
    queue.enqueue_tick()  # what S01-23's schedule publishes
    done = threading.Event()
    with start_worker(celery, queues=[GRAPH_QUEUE], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(150):
            if h.sql("SELECT count(*) FROM entity_resolution_runs WHERE status = 'succeeded'")[0][0] or done.wait(0.2):
                break
    assert h.sql('SELECT status, promoted FROM entity_resolution_runs') == [("succeeded", 2)]
    assert r.exists(LOCK_KEY) == 0 and queued(r) == 0
    assert h.sql("SELECT subject, status FROM job_deliveries ORDER BY subject") == [
        (LOCK_KEY, "completed"), ("tessera:graph:tick", "completed")]
