"""The graph queue and its Celery worker (S01-22, #141), against real Redis and Postgres.

Ports of the worker and trigger groups of `backend/tests/entityResolution.test.ts` ("the graph job", "POST /graph/resolution-runs"),
with BullMQ's constant `jobId` becoming one Redis key. The enqueue is the real path (`send_task` onto a Redis broker), so a second
press that added a second message would show up as a second entry in the `graph` list."""

import threading

import pytest
import redis
from celery.contrib.testing.worker import start_worker

from tessera.celery_app import GRAPH_QUEUE, make_celery_app
from tessera.graph.queue import LOCK_KEY, GraphQueue
from tessera.graph.tasks import WorkerContext, handle_run, handle_tick, register_tasks
from tessera.settings import Settings
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import admin, call  # noqa: F401
from tests.test_entity_resolution import FLOOR, Graph


@pytest.fixture
def r(redis_url):
    client = redis.from_url(redis_url)
    client.flushdb()
    return client


@pytest.fixture
def queue(h, redis_url, r):  # noqa: F811
    return GraphQueue(make_celery_app(redis_url), r, h._engine)


def queued(r) -> int:
    return r.llen(GRAPH_QUEUE)


def context(h, redis_url, queue):  # noqa: F811
    config = Settings(database_url="postgresql://unused", redis_url=redis_url, _env_file=None)
    return WorkerContext(engine=h._engine, queue=queue, settings=config)


def test_a_second_press_while_the_first_is_queued_adds_no_job(queue, r):
    assert queue.enqueue_run() is True
    assert queue.enqueue_run() is False
    assert queued(r) == 1
    assert r.ttl(LOCK_KEY) > 24 * 3600  # a queued job holds its id for as long as it waits, like BullMQ's constant job id


def test_the_tick_enqueues_through_the_same_lock_rather_than_running_a_pass(h, redis_url, queue, r):  # noqa: F811
    assert handle_tick(context(h, redis_url, queue)) is True
    assert handle_tick(context(h, redis_url, queue)) is False  # a press on the hour is not a second run
    assert queued(r) == 1
    assert h.sql("SELECT count(*) FROM entity_resolution_runs")[0][0] == 0  # the tick only enqueues


def test_a_worker_taking_the_job_shortens_the_expiry_and_only_the_owner_can_free_it(h, queue, r):  # noqa: F811
    queue.enqueue_run()
    task_id = r.get(LOCK_KEY).decode()
    queue.mark_running("someone-else")
    assert r.ttl(LOCK_KEY) > 24 * 3600
    queue.mark_running(task_id)
    assert 0 < r.ttl(LOCK_KEY) <= 3600
    queue.release("an-older-job")
    assert r.exists(LOCK_KEY) == 1
    queue.release(task_id)
    h.sql("UPDATE job_deliveries SET status = 'completed'")  # what the worker's run_delivery does when the job ends
    assert r.exists(LOCK_KEY) == 0 and queue.enqueue_run() is True


def test_a_publish_that_fails_leaves_an_unknown_receipt_that_blocks_a_second_press(h, r):  # noqa: F811
    broken = GraphQueue(make_celery_app("redis://127.0.0.1:1/0"), r, h._engine)  # the broker is unreachable
    with pytest.raises(Exception):  # noqa: B017
        broken.enqueue_run()
    assert h.sql("SELECT status FROM job_deliveries") == [("unknown",)]  # the broker may have taken it: an operator reconciles
    assert broken.enqueue_run() is False


def test_the_run_job_resolves_records_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    g = Graph(h)
    g.co_mention(g.publisher("job.example"), ["Ada Lovelace", "Grace Hopper"], FLOOR)
    queue.enqueue_run()
    run = handle_run(context(h, redis_url, queue), r.get(LOCK_KEY).decode())
    assert (run["status"], run["promoted"], run["edgesBuilt"]) == ("succeeded", 2, 1)
    assert h.sql('SELECT status, promoted, "edgesBuilt" FROM entity_resolution_runs') == [("succeeded", 2, 1)]
    assert r.exists(LOCK_KEY) == 0


def test_a_job_that_raises_still_frees_the_lock(h, redis_url, queue, r, monkeypatch):  # noqa: F811
    queue.enqueue_run()

    def refuse(*_args):
        raise RuntimeError("engine gone")

    monkeypatch.setattr("tessera.graph.tasks.run_entity_resolution", refuse)
    with pytest.raises(RuntimeError, match="engine gone"):
        handle_run(context(h, redis_url, queue), r.get(LOCK_KEY).decode())
    assert r.exists(LOCK_KEY) == 0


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
    register_tasks(celery, context(h, redis_url, GraphQueue(celery, r, h._engine)))
    queue.enqueue_tick()  # what S01-23's schedule publishes
    done = threading.Event()
    with start_worker(celery, queues=[GRAPH_QUEUE], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(150):
            if h.sql("SELECT count(*) FROM entity_resolution_runs WHERE status = 'succeeded'")[0][0] or done.wait(0.2):
                break
    assert h.sql('SELECT status, promoted FROM entity_resolution_runs') == [("succeeded", 2)]
    assert r.exists(LOCK_KEY) == 0 and queued(r) == 0
