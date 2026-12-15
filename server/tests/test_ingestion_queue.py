"""The ingestion queue, the trigger route and the Celery worker (S01-19, #138), against real Redis and Postgres.

Ports of the queue groups of `backend/tests/ingestion.test.ts`, with BullMQ's `jobId: connectorId` rule becoming a Redis key. The
dedupe cases every pipeline shares (a second press, the expiry, owner-only release, a failed publish) are in `test_jobs.py`.
The enqueue is the real path (`send_task` onto a Redis broker), never Celery's eager mode, so a second press that adds a second
message would show up as a second entry in the `ingestion` list. The worker test runs a real Celery worker in this process."""

import threading
import uuid
from pathlib import Path

import pytest
import redis
from celery.contrib.testing.worker import start_worker

from tessera.celery_app import INGESTION_QUEUE, make_celery_app
from tessera.ingestion.run_connector import RunConnectorDeps
from tessera.ingestion.tasks import WorkerContext, register_tasks
from tessera.jobs import INGESTION, JobQueue
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_readers import API

FEED = Path(__file__).parent / "fixtures" / "ingestion" / "rss" / "npr-world.xml"


@pytest.fixture
def r(redis_url):
    client = redis.from_url(redis_url)
    client.flushdb()
    return client


@pytest.fixture
def queue(h, redis_url, r):  # noqa: F811
    return JobQueue(INGESTION, make_celery_app(redis_url), r, h._engine)


def queued(r) -> int:
    return r.llen(INGESTION_QUEUE)


def lock_key(connector) -> str:
    return f"tessera:ingestion:run:{connector}"


def enqueue(queue, connector) -> bool:
    return queue.enqueue_run({"connectorId": str(connector)})


def run_task(h, queue, deps=None):  # noqa: F811
    """The registered run task, as a worker executes it: receipt claim, lock held, then the job."""
    register_tasks(queue.celery, WorkerContext(
        engine=h._engine, queue=queue, deps=deps or RunConnectorDeps(),
        retention_window_days=h.client.app.state.settings.retention_window_days,
    ))
    return queue.celery.tasks["ingestion.run_connector.v1"]


def add_connector(h, name="Dedupe feed", enabled=True) -> str:  # noqa: F811
    return str(h.sql(
        "INSERT INTO ingestion_connectors (name, kind, endpoint, enabled, \"feedProvidesFullText\") "
        "VALUES (:n, 'rss', 'https://feed.example/feed.xml', :e, false) RETURNING id",
        n=name, e=enabled,
    )[0][0])


def post_run(h, connector_id, sub="user_a"):  # noqa: F811
    return h.client.post(f"{API}/ingestion/connectors/{connector_id}/run", headers=h.headers(sub))


# --- the dedupe: one run per connector at a time ------------------------------------------------

def test_different_connectors_queue_independently(queue, r):
    assert enqueue(queue, uuid.uuid4()) and enqueue(queue, uuid.uuid4())
    assert queued(r) == 2


# --- the trigger route --------------------------------------------------------------------------

def test_the_trigger_answers_202_and_a_second_press_is_accepted_without_a_second_job(h, r):  # noqa: F811
    h.add_user("user_a", role="admin")
    connector = add_connector(h)
    first, second = post_run(h, connector), post_run(h, connector)
    assert (first.status_code, first.json()) == (202, {"connectorId": connector, "status": "accepted"})
    assert (second.status_code, second.json()) == (202, {"connectorId": connector, "status": "accepted"})
    assert queued(r) == 1
    assert h.sql("SELECT count(*) FROM ingestion_runs")[0][0] == 0  # the trigger never runs anything itself


def test_a_disabled_connector_is_refused_and_nothing_is_queued(h, r):  # noqa: F811
    h.add_user("user_a", role="admin")
    response = post_run(h, add_connector(h, enabled=False))
    assert (response.status_code, response.json()) == (422, {"error": "Connector is disabled"})
    assert queued(r) == 0


def test_a_student_cannot_trigger_a_run(h, r):  # noqa: F811
    h.add_user("user_s", role="student")
    assert post_run(h, add_connector(h), sub="user_s").status_code == 403
    assert queued(r) == 0


# --- run history reads Postgres, never the queue ------------------------------------------------

def test_run_history_and_the_run_page_work_with_the_worker_stopped(h, r):  # noqa: F811
    """A job sits in the queue and no worker ever takes it: the console still shows the connector, its past runs and their articles."""
    h.add_user("user_a", role="admin")
    connector = add_connector(h)
    post_run(h, connector)
    assert queued(r) == 1
    run = str(h.sql(
        'INSERT INTO ingestion_runs ("connectorId", "connectorName", status, "startedAt", "completedAt", discovered, inserted, duplicate, enriched, failed) '
        "VALUES (:c, 'Dedupe feed', 'succeeded', now(), now(), 1, 1, 0, 0, 0) RETURNING id",
        c=connector,
    )[0][0])
    publisher = h.sql("INSERT INTO publishers (name, domain) VALUES ('Queue Pub', 'queue.example') RETURNING id")[0][0]
    h.sql(
        'INSERT INTO articles ("publisherId", title, url, "analysisTextMode", "publishedAt", "ingestionRunId") '
        "VALUES (:p, 'From the run', 'https://queue.example/a', 'feed_excerpt', now(), :run)",
        p=publisher, run=run,
    )
    dashboard = h.client.get(f"{API}/dashboard/admin", headers=h.headers("user_a"))
    assert dashboard.status_code == 200
    assert [c["id"] for c in dashboard.json()["connectors"]] == [connector]
    page = h.client.get(f"{API}/ingestion/runs/{run}/articles", headers=h.headers("user_a"))
    assert page.status_code == 200
    assert [(a["title"], a["story"]) for a in page.json()["items"]] == [("From the run", None)]
    assert queued(r) == 1  # reading history did not consume the job


# --- the worker ---------------------------------------------------------------------------------

def test_a_real_worker_runs_the_job_records_the_run_and_frees_the_connector(h, redis_url, r):  # noqa: F811
    h.add_user("user_a", role="admin")
    connector = add_connector(h)
    celery = make_celery_app(redis_url)
    context = WorkerContext(
        engine=h._engine, queue=JobQueue(INGESTION, celery, r, h._engine),
        deps=RunConnectorDeps(fetch_text=lambda _url: FEED.read_text(encoding="utf-8"), fetch_page=lambda _u: pytest.fail("no page fetch")),
        retention_window_days=h.client.app.state.settings.retention_window_days,
    )
    register_tasks(celery, context)
    done = threading.Event()
    assert post_run(h, connector).status_code == 202  # published by the API's own Celery app, as in production
    with start_worker(celery, queues=[INGESTION_QUEUE], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(100):
            if h.sql("SELECT count(*) FROM ingestion_runs WHERE status = 'succeeded'")[0][0] or done.wait(0.2):
                break
    runs = h.sql('SELECT status, discovered, inserted, "connectorId" FROM ingestion_runs')
    assert [(s, c) for s, _, _, c in runs] == [("succeeded", uuid.UUID(connector))]
    assert runs[0][1] > 0 and runs[0][1] == runs[0][2]
    assert r.exists(lock_key(connector)) == 0
    assert queued(r) == 0


def test_a_trigger_while_the_job_is_running_adds_no_second_job(h, queue, r, monkeypatch):  # noqa: F811
    h.add_user("user_a", role="admin")
    connector = add_connector(h)
    assert post_run(h, connector).status_code == 202
    task_id = r.get(lock_key(connector)).decode()
    queue_message = r.lpop(INGESTION_QUEUE)  # a worker has taken the message off the broker
    assert queue_message is not None and queued(r) == 0
    seen: dict[str, object] = {}

    def run_while_pressed(_engine, _connector, _deps):
        seen["second"] = post_run(h, connector)  # the Admin presses Run again mid-run
        seen["queued"] = queued(r)
        seen["ttl"] = r.ttl(lock_key(connector))

    monkeypatch.setattr("tessera.ingestion.tasks.run_connector", run_while_pressed)
    run_task(h, queue).apply(args=[{"connectorId": connector}], task_id=task_id, throw=True)
    assert seen["second"].status_code == 202 and seen["queued"] == 0  # accepted, and no second message
    assert 0 < seen["ttl"] <= 3600
    assert r.exists(lock_key(connector)) == 0  # the job's end frees it


def test_a_job_for_a_deleted_connector_is_a_quiet_no_op_that_frees_its_id(h, queue, r):  # noqa: F811
    connector = uuid.uuid4()
    enqueue(queue, connector)
    run_task(h, queue).apply(args=[{"connectorId": str(connector)}], task_id=r.get(lock_key(connector)).decode(), throw=True)
    assert h.sql("SELECT count(*) FROM ingestion_runs")[0][0] == 0
    assert r.exists(lock_key(connector)) == 0
    assert h.sql("SELECT status FROM job_deliveries") == [("completed",)]


@pytest.mark.parametrize("payload", [{}, {"connectorId": ""}, None, {"connectorId": "not-a-uuid"}])
def test_a_malformed_job_fails_loudly(h, queue, payload):  # noqa: F811
    with pytest.raises(ValueError, match="malformed connectorId"):
        run_task(h, queue).apply(args=[payload], throw=True)
    assert h.sql("SELECT count(*) FROM job_deliveries")[0][0] == 0  # refused before any receipt
