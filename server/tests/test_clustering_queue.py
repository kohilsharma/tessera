"""The clustering queue and its Celery worker (S01-21, #140), against real Redis and Postgres.

Ports of the worker group of `backend/tests/clustering.test.ts` ("the clustering worker job") and the trigger's, with BullMQ's constant
`jobId` becoming one Redis key. The enqueue is the real path (`send_task` onto a Redis broker), so a second press that added a second
message would show up as a second entry in the `clustering` list."""

import threading

import pytest
import redis
from celery.contrib.testing.worker import start_worker

from tessera.celery_app import CLUSTERING_QUEUE, make_celery_app
from tessera.clustering.queue import LOCK_KEY, ClusteringQueue
from tessera.clustering.tasks import WorkerContext, handle_run, handle_tick, register_tasks
from tessera.settings import Settings
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import World, hours_ago


@pytest.fixture
def r(redis_url):
    client = redis.from_url(redis_url)
    client.flushdb()
    return client


@pytest.fixture
def queue(h, redis_url, r):  # noqa: F811
    return ClusteringQueue(make_celery_app(redis_url), r, h._engine)


def queued(r) -> int:
    return r.llen(CLUSTERING_QUEUE)


def context(h, redis_url, queue, **settings):  # noqa: F811
    config = Settings(database_url="postgresql://unused", redis_url=redis_url, **{"embedding_provider": "mock", "synthesis_provider": "mock", **settings}, _env_file=None)
    return WorkerContext(engine=h._engine, queue=queue, settings=config)


def two_identical_reports(w) -> None:
    for domain in ("one.example", "two.example"):
        w.article(w.publisher(domain), "Same words in both reports", published=hours_ago(1))  # identical Mock text: cosine 1


def test_a_second_press_while_the_first_is_queued_adds_no_job(queue, r):
    assert queue.enqueue_run() is True
    assert queue.enqueue_run() is False
    assert queued(r) == 1
    assert r.ttl(LOCK_KEY) > 24 * 3600  # a queued job holds its id for as long as it waits, like BullMQ's constant job id


def test_the_tick_enqueues_through_the_same_lock_so_a_press_on_the_hour_is_not_a_second_run(h, redis_url, queue, r):  # noqa: F811
    assert queue.enqueue_run() is True
    assert handle_tick(context(h, redis_url, queue)) is False
    assert queued(r) == 1
    r.delete(LOCK_KEY)
    h.sql("UPDATE job_deliveries SET status = 'completed'")  # what the worker's run_delivery does when the job ends
    assert handle_tick(context(h, redis_url, queue)) is True and queued(r) == 2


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
    broken = ClusteringQueue(make_celery_app("redis://127.0.0.1:1/0"), r, h._engine)  # the broker is unreachable
    with pytest.raises(Exception):  # noqa: B017
        broken.enqueue_run()
    assert h.sql("SELECT status FROM job_deliveries") == [("unknown",)]  # the broker may have taken it: an operator reconciles
    assert broken.enqueue_run() is False


def test_the_run_job_clusters_records_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    w = World(h)
    two_identical_reports(w)
    queue.enqueue_run()
    run = handle_run(context(h, redis_url, queue), r.get(LOCK_KEY).decode())
    assert (run["status"], run["embedded"], run["storiesCreated"], run["seeded"]) == ("succeeded", 2, 1, 2)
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
        handle_run(context(h, redis_url, queue, embedding_provider="nonsense"), r.get(LOCK_KEY).decode())
    assert h.sql("SELECT count(*) FROM clustering_runs")[0][0] == 0 and r.exists(LOCK_KEY) == 0


def test_a_real_worker_runs_the_tick_then_the_run_and_frees_the_lock(h, redis_url, queue, r):  # noqa: F811
    w = World(h)
    two_identical_reports(w)
    celery = make_celery_app(redis_url)
    worker_context = context(h, redis_url, ClusteringQueue(celery, r, h._engine))
    register_tasks(celery, worker_context)
    queue.enqueue_tick()  # what S01-23's schedule publishes
    done = threading.Event()
    with start_worker(celery, queues=[CLUSTERING_QUEUE], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(150):
            if h.sql("SELECT count(*) FROM clustering_runs WHERE status = 'succeeded'")[0][0] or done.wait(0.2):
                break
    assert h.sql('SELECT status, "storiesCreated" FROM clustering_runs') == [("succeeded", 1)]
    assert r.exists(LOCK_KEY) == 0 and queued(r) == 0
