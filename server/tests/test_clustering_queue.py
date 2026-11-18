"""The clustering queue and its Celery worker (S01-21, #140), against real Redis and Postgres.

Ports of the worker group of `backend/tests/clustering.test.ts` ("the clustering worker job") and the trigger's, with BullMQ's constant
`jobId` becoming one Redis key. The enqueue is the real path (`send_task` onto a Redis broker), so a second press that added a second
message would show up as a second entry in the `clustering` list. The dedupe cases every pipeline shares are in `test_jobs.py`."""

import threading

import pytest
import redis
from celery.contrib.testing.worker import start_worker

from tessera.celery_app import CLUSTERING_QUEUE, make_celery_app
from tessera.clustering.tasks import WorkerContext, handle_run, register_tasks
from tessera.jobs import CLUSTERING, JobQueue
from tessera.settings import Settings
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import World, hours_ago

LOCK_KEY = "tessera:clustering:run:clustering-run"


@pytest.fixture
def r(redis_url):
    client = redis.from_url(redis_url)
    client.flushdb()
    return client


@pytest.fixture
def queue(h, redis_url, r):  # noqa: F811
    return JobQueue(CLUSTERING, make_celery_app(redis_url), r, h._engine)


def queued(r) -> int:
    return r.llen(CLUSTERING_QUEUE)


def context(h, redis_url, queue, **settings):  # noqa: F811
    config = Settings(database_url="postgresql://unused", redis_url=redis_url, **{"embedding_provider": "mock", "synthesis_provider": "mock", **settings}, _env_file=None)
    return WorkerContext(engine=h._engine, queue=queue, settings=config)


def deliver(h, redis_url, queue, r, **settings):  # noqa: F811
    """The queued run, executed by its registered task as a worker would: receipt claim, lock held, then the pass."""
    register_tasks(queue.celery, context(h, redis_url, queue, **settings))
    queue.celery.tasks[CLUSTERING.run_task].apply(task_id=r.get(LOCK_KEY).decode(), throw=True)


def two_identical_reports(w) -> None:
    for domain in ("one.example", "two.example"):
        w.article(w.publisher(domain), "Same words in both reports", published=hours_ago(1))  # identical Mock text: cosine 1


def test_the_run_job_clusters_records_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    w = World(h)
    two_identical_reports(w)
    queue.enqueue_run()
    deliver(h, redis_url, queue, r)
    assert h.sql('SELECT status, embedded, "storiesCreated", seeded FROM clustering_runs') == [("succeeded", 2, 1, 2)]
    assert r.exists(LOCK_KEY) == 0
    # Mock naming: the offline clone runs the same code path (ADR-0023), and says so in the title.
    assert w.sql("SELECT title FROM stories")[0][0] == "[mock] Same words in both reports"


def test_a_synthesis_block_that_cannot_build_a_provider_seeds_and_names_nothing_rather_than_failing(h, redis_url, queue):  # noqa: F811
    """Naming resolves its provider inside the call, so a half-configured SYNTHESIS_* block costs a title, not the pass."""
    w = World(h)
    two_identical_reports(w)
    run = handle_run(context(h, redis_url, queue, synthesis_provider="openai", synthesis_api_key=""))
    assert (run["status"], run["errorSummary"], run["storiesCreated"]) == ("succeeded", None, 1)
    assert w.sql("SELECT title FROM stories")[0][0] == "Same words in both reports"  # the medoid's own title


def test_a_misconfigured_embedder_fails_the_job_before_any_run_row_and_still_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    queue.enqueue_run()
    with pytest.raises(ValueError, match="EMBEDDING_PROVIDER"):
        deliver(h, redis_url, queue, r, embedding_provider="nonsense")
    assert h.sql("SELECT count(*) FROM clustering_runs")[0][0] == 0 and r.exists(LOCK_KEY) == 0
    assert h.sql("SELECT status FROM job_deliveries") == [("failed",)]


def test_a_real_worker_runs_the_tick_then_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    w = World(h)
    two_identical_reports(w)
    celery = make_celery_app(redis_url)
    worker_context = context(h, redis_url, JobQueue(CLUSTERING, celery, r, h._engine))
    register_tasks(celery, worker_context)
    queue.enqueue_tick()  # what S01-23's schedule publishes
    done = threading.Event()
    with start_worker(celery, queues=[CLUSTERING_QUEUE], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(150):
            if h.sql("SELECT count(*) FROM clustering_runs WHERE status = 'succeeded'")[0][0] or done.wait(0.2):
                break
    assert h.sql('SELECT status, "storiesCreated" FROM clustering_runs') == [("succeeded", 1)]
    assert r.exists(LOCK_KEY) == 0 and queued(r) == 0
    assert h.sql("SELECT subject, status FROM job_deliveries ORDER BY subject") == [
        (LOCK_KEY, "completed"), ("tessera:clustering:tick", "completed")]
