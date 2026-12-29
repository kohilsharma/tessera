"""S01-23: one scheduling owner, tested at the Beat/worker/queue seams with real Redis."""

import base64
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import text

from tessera.celery_app import make_celery_app
from tessera.jobs import (
    BEAT_KEY, CLUSTERING, GRAPH, INGESTION, RUNNING_TTL_SECONDS, BeatScheduler, JobQueue, enqueue_one_run, publish_delivery,
    refuse_bullmq_schedules, run_delivery, run_holding_lock,
)
from tests.test_auth import h  # noqa: F401
from tests.test_ingestion_queue import FEED, add_connector

FAMILIES = ["ingestion", "clustering", "graph"]
PIPELINE = {"ingestion": INGESTION, "clustering": CLUSTERING, "graph": GRAPH}


def a_run(family):
    """A payload for one run, and the task name and lock key it must use: written out, since operators and clients read them."""
    if family == "ingestion":
        payload = {"connectorId": str(uuid.uuid4())}
        return payload, "ingestion.run_connector.v1", f"tessera:ingestion:run:{payload['connectorId']}"
    return None, f"{family}.run.v1", {"clustering": "tessera:clustering:run:clustering-run", "graph": "tessera:graph:run:graph-run"}[family]


def test_worker_startup_refuses_leftover_bullmq_repeatables(redis_url, r):
    r.zadd("bull:ingestion:repeat", {"tick": 1})
    with pytest.raises(RuntimeError, match="BullMQ"):
        make_celery_app(redis_url).Worker(queues=["ingestion"], pool="solo", concurrency=1)


@pytest.fixture
def r(redis_url):
    client = Redis.from_url(redis_url)
    client.flushdb()
    yield client
    client.flushdb()


def test_one_beat_publishes_the_reference_intervals_over_two_controlled_hours(redis_url, r, monkeypatch):
    app = make_celery_app(redis_url)
    now = datetime(2026, 11, 13, 9, 59, 59, tzinfo=UTC)
    monkeypatch.setattr(app, "now", lambda: now)
    scheduler = BeatScheduler(app=app)
    try:
        for seconds in range(7200):
            now += timedelta(seconds=1)
            while scheduler.tick() == 0:
                pass
        assert [r.llen(q) for q in ("ingestion", "clustering", "graph")] == [16, 2, 2]
        ingestion = [json.loads(message) for message in r.lrange("ingestion", 0, -1)]
        assert [sum(message["headers"]["task"] == task for message in ingestion)
                for task in ("ingestion.tick.v1", "heartbeat.ping.v1")] == [8, 8]
        assert {datetime.fromisoformat(message["headers"]["id"].split(".v1:")[1]).minute
                for message in ingestion} == {0, 15, 30, 45}
        assert all(datetime.fromisoformat(json.loads(message)["headers"]["id"].split(".v1:")[1]).minute == 5
                   for message in r.lrange("clustering", 0, -1))
        assert all(datetime.fromisoformat(json.loads(message)["headers"]["id"].split(".v1:")[1]).minute == 20
                   for message in r.lrange("graph", 0, -1))
    finally:
        scheduler.close()


def test_beat_schedules_the_heartbeat_on_ingestion_every_quarter_hour(redis_url):
    entry = make_celery_app(redis_url).conf.beat_schedule["heartbeat-quarter-hour"]
    assert entry["task"] == "heartbeat.ping.v1"
    assert entry["schedule"].minute == {0, 15, 30, 45}
    assert entry["options"] == {"queue": "ingestion"}


def test_heartbeat_task_without_a_url_makes_no_request(redis_url, monkeypatch):
    import tessera.ingestion.tasks as ingestion_tasks

    app = make_celery_app(redis_url)
    ingestion_tasks.register_tasks(app, SimpleNamespace(heartbeat_url=""))
    monkeypatch.setattr(ingestion_tasks.httpx, "get", lambda *_args, **_kwargs: pytest.fail("heartbeat sent"))

    app.tasks["heartbeat.ping.v1"].apply(throw=True)


def finished_run(h, status="succeeded", minutes_ago=5):
    h.sql('INSERT INTO ingestion_runs (status, "startedAt", "completedAt") VALUES (:s, now() - interval \'2 hours\', now() - make_interval(mins => :m))',
          s=status, m=minutes_ago)


@pytest.mark.parametrize(("run", "open_receipt"), [(None, None), (("failed", 5), None), (("succeeded", 61), None), (("succeeded", 5), "queued"), (("succeeded", 5), "running")])
def test_heartbeat_is_withheld_when_no_news_comes_in_or_a_job_is_stuck(h, redis_url, monkeypatch, caplog, run, open_receipt):
    """2026-12-25: every connector was blocked for eight hours while the pings, on the same worker, stayed green."""
    import tessera.ingestion.tasks as ingestion_tasks

    if run:
        finished_run(h, *run)
    if open_receipt:
        h.sql('INSERT INTO job_deliveries ("taskId", subject, status, "startedAt") VALUES (\'t\', \'s\', :s, now() - interval \'61 minutes\')', s=open_receipt)
    app = make_celery_app(redis_url)
    ingestion_tasks.register_tasks(app, SimpleNamespace(heartbeat_url="https://health.example/ping", engine=h._engine))
    monkeypatch.setattr(ingestion_tasks.httpx, "get", lambda *_args, **_kwargs: pytest.fail("heartbeat sent"))

    with caplog.at_level(logging.WARNING, logger="tessera.ingestion"):
        app.tasks["heartbeat.ping.v1"].apply(throw=True)
    assert [record.getMessage() for record in caplog.records] == [
        "heartbeat withheld: no ingestion run succeeded in the last hour, a job has been open for longer, or clustering keeps failing"]


@pytest.mark.parametrize(("last_success_minutes_ago", "pinged"), [(None, False), (185, False), (125, True)])
def test_heartbeat_is_withheld_when_no_clustering_pass_succeeds_for_three_hours(h, redis_url, monkeypatch, last_success_minutes_ago, pinged):
    """A failed pass no longer leaves an open receipt when the embedding host is slow, so the ping has to look at the passes themselves."""
    import tessera.ingestion.tasks as ingestion_tasks

    finished_run(h)
    passes = [("failed", 65), ("failed", 5)] + ([("succeeded", last_success_minutes_ago)] if last_success_minutes_ago else [])
    for status, minutes in passes:
        h.sql('INSERT INTO clustering_runs (status, "startedAt", "completedAt") VALUES (:s, now() - make_interval(mins => :m + 1), now() - make_interval(mins => :m))',
              s=status, m=minutes)
    sent = []
    monkeypatch.setattr(ingestion_tasks.httpx, "get", lambda url, **_kwargs: sent.append(url) or httpx.Response(200, request=httpx.Request("GET", url)))
    app = make_celery_app(redis_url)
    ingestion_tasks.register_tasks(app, SimpleNamespace(heartbeat_url="https://health.example/ping", engine=h._engine))
    app.tasks["heartbeat.ping.v1"].apply(throw=True)
    assert bool(sent) is pinged


def test_heartbeat_task_gets_the_configured_url_once_without_logging_it(h, redis_url, r, monkeypatch, caplog):
    import tessera.ingestion.tasks as ingestion_tasks

    finished_run(h)
    h.sql('INSERT INTO job_deliveries ("taskId", subject, status, "startedAt") VALUES (\'t\', \'s\', \'running\', now() - interval \'59 minutes\')')
    url = "https://health.example/ping"
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, request=request)

    def get(configured_url, timeout):
        assert (configured_url, timeout) == (url, 10)
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            return client.get(configured_url, timeout=timeout)

    app = make_celery_app(redis_url)
    ingestion_tasks.register_tasks(app, SimpleNamespace(heartbeat_url=url, engine=h._engine))
    monkeypatch.setattr(ingestion_tasks.httpx, "get", get)

    with caplog.at_level(logging.INFO):
        app.tasks["heartbeat.ping.v1"].apply(throw=True)
    assert [(str(request.url), request.method) for request in requests] == [(url, "GET")]
    assert url not in caplog.text
    assert h.sql("SELECT count(*) FROM job_deliveries")[0][0] == 1  # only the one above: a ping writes no receipt
    assert r.dbsize() == 0


@pytest.mark.parametrize(("failure", "error_type"), [("status", "HTTPStatusError"), ("connection", "ConnectError")])
def test_heartbeat_task_swallows_failures_and_logs_only_their_type(h, redis_url, monkeypatch, caplog, failure, error_type):
    import tessera.ingestion.tasks as ingestion_tasks

    finished_run(h)
    url = "https://health.example/secret-path"
    requests = []

    def handle(request):
        requests.append(request)
        if failure == "status":
            return httpx.Response(500, request=request)
        raise httpx.ConnectError("connection refused", request=request)

    def get(configured_url, timeout):
        assert (configured_url, timeout) == (url, 10)
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            return client.get(configured_url, timeout=timeout)

    app = make_celery_app(redis_url)
    ingestion_tasks.register_tasks(app, SimpleNamespace(heartbeat_url=url, engine=h._engine))
    monkeypatch.setattr(ingestion_tasks.httpx, "get", get)

    with caplog.at_level(logging.WARNING, logger="tessera.ingestion"):
        app.tasks["heartbeat.ping.v1"].apply(throw=True)
    assert [record.getMessage() for record in caplog.records] == [f"heartbeat ping failed: {error_type}"]
    assert len(requests) == 1
    assert url not in caplog.text


def test_two_controlled_hours_execute_one_domain_run_per_interval(h, redis_url, r, monkeypatch):
    from tessera.ingestion.tasks import WorkerContext as IngestionContext, register_tasks as ingestion_tasks
    from tessera.ingestion.run_connector import RunConnectorDeps
    from tessera.clustering.tasks import WorkerContext as ClusteringContext, register_tasks as clustering_tasks
    from tessera.graph.tasks import WorkerContext as GraphContext, register_tasks as graph_tasks
    from tessera.settings import Settings

    add_connector(h)
    apps = {family: make_celery_app(redis_url) for family in ("ingestion", "clustering", "graph")}
    config = Settings(database_url="postgresql://unused", redis_url=redis_url, embedding_provider="mock", synthesis_provider="mock", _env_file=None)
    ingestion_tasks(apps["ingestion"], IngestionContext(
        h._engine, JobQueue(INGESTION, apps["ingestion"], r, h._engine), RunConnectorDeps(fetch_text=lambda _url: FEED.read_text()),
        h.client.app.state.settings.retention_window_days,
    ))
    clustering_tasks(apps["clustering"], ClusteringContext(h._engine, JobQueue(CLUSTERING, apps["clustering"], r, h._engine), config))
    graph_tasks(apps["graph"], GraphContext(h._engine, JobQueue(GRAPH, apps["graph"], r, h._engine), config))
    beat = make_celery_app(redis_url)
    now = datetime(2026, 11, 13, 9, 59, 59, tzinfo=UTC)
    monkeypatch.setattr(beat, "now", lambda: now)
    scheduler = BeatScheduler(app=beat)
    try:
        for _ in range(7200):
            now += timedelta(seconds=1)
            while scheduler.tick() == 0:
                pass
            for family, app in apps.items():
                while message := r.rpop(family):
                    delivery = json.loads(message)
                    args, kwargs, _embed = json.loads(base64.b64decode(delivery["body"]))
                    app.tasks[delivery["headers"]["task"]].apply(args=args, kwargs=kwargs, task_id=delivery["headers"]["id"], throw=True)
        assert [h.sql(f"SELECT count(*) FROM {table}")[0][0]
                for table in ("ingestion_runs", "clustering_runs", "entity_resolution_runs")] == [8, 2, 2]
        assert h.sql("SELECT count(*) FROM job_deliveries WHERE status != 'completed'")[0][0] == 0
    finally:
        scheduler.close()


def test_a_second_beat_refuses_and_shutdown_releases_ownership(redis_url, r):
    first = BeatScheduler(app=make_celery_app(redis_url))
    with pytest.raises(RuntimeError, match="Beat"):
        BeatScheduler(app=make_celery_app(redis_url))
    first.close()
    second = BeatScheduler(app=make_celery_app(redis_url))
    second.close()


def test_late_duplicate_of_a_scheduled_tick_cannot_fan_out_twice(h, redis_url, r):
    from tessera.ingestion.tasks import WorkerContext, register_tasks
    from tessera.ingestion.run_connector import RunConnectorDeps

    connector = add_connector(h)
    app = make_celery_app(redis_url)
    register_tasks(app, WorkerContext(
        h._engine, JobQueue(INGESTION, app, r, h._engine), RunConnectorDeps(), h.client.app.state.settings.retention_window_days,
    ))
    task_id = "ingestion.tick.v1:2026-11-13T10:00:00+00:00"
    app.tasks["ingestion.tick.v1"].apply(task_id=task_id, throw=True)
    assert r.llen("ingestion") == 1
    # The connector finished before a duplicate tick arrived; a replay must not enqueue a new invocation.
    h.sql("UPDATE job_deliveries SET status = 'completed' WHERE status = 'queued'")
    r.delete(f"tessera:ingestion:run:{connector}")
    app.tasks["ingestion.tick.v1"].apply(task_id=task_id, throw=True)
    assert r.llen("ingestion") == 1


def test_beat_renews_its_lease_and_stops_if_it_expires(redis_url, r):
    first = BeatScheduler(app=make_celery_app(redis_url))
    r.expire(BEAT_KEY, 1)
    first.tick()
    assert r.ttl(BEAT_KEY) > 20
    r.delete(BEAT_KEY)  # controlled expiry of a crashed owner
    second = BeatScheduler(app=make_celery_app(redis_url))
    with pytest.raises(RuntimeError, match="lost"):
        first.tick()
    first.close()  # an old process cannot free the new owner's lease
    assert r.exists(BEAT_KEY)
    second.close()


@pytest.mark.parametrize("family", ["ingestion", "clustering", "graph"])
def test_duplicate_delivery_through_a_real_worker_creates_one_run_and_survives_redis_key_loss(h, redis_url, r, family):
    import threading
    from celery.contrib.testing.worker import start_worker
    from tessera.ingestion.run_connector import RunConnectorDeps
    from tessera.ingestion.tasks import WorkerContext as IngestionContext, register_tasks as ingestion_tasks
    from tessera.clustering.tasks import WorkerContext as ClusteringContext, register_tasks as clustering_tasks
    from tessera.graph.tasks import WorkerContext as GraphContext, register_tasks as graph_tasks
    from tessera.settings import Settings

    app = make_celery_app(redis_url)
    settings = Settings(database_url="postgresql://unused", redis_url=redis_url, embedding_provider="mock", synthesis_provider="mock", _env_file=None)
    queue = JobQueue(PIPELINE[family], app, r, h._engine)
    payload, task, key = a_run(family)
    if family == "ingestion":
        connector = add_connector(h)
        payload, key, table = {"connectorId": connector}, f"tessera:ingestion:run:{connector}", "ingestion_runs"
        ingestion_tasks(app, IngestionContext(
            h._engine, queue, RunConnectorDeps(fetch_text=lambda _url: FEED.read_text()), settings.retention_window_days,
        ))
    elif family == "clustering":
        clustering_tasks(app, ClusteringContext(h._engine, queue, settings))
        table = "clustering_runs"
    else:
        graph_tasks(app, GraphContext(h._engine, queue, settings))
        table = "entity_resolution_runs"
    args = [] if payload is None else [payload]
    queue.enqueue_run(payload)
    task_id = r.get(key).decode()
    r.delete(key)
    assert queue.enqueue_run(payload) is False
    app.send_task(task, args=args, queue=family, task_id=task_id)
    done = threading.Event()
    with start_worker(app, queues=[family], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(100):
            if h.sql("SELECT count(*) FROM job_deliveries WHERE status = 'completed'")[0][0]:
                break
            done.wait(0.1)
    assert h.sql(f"SELECT count(*) FROM {table}")[0][0] == 1
    assert h.sql("SELECT status FROM job_deliveries") == [("completed",)]
    r.flushdb()  # a lost Redis key cannot erase the receipt
    app.send_task(task, args=args, queue=family, task_id=task_id)
    with start_worker(app, queues=[family], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        done.wait(1)
    assert h.sql(f"SELECT count(*) FROM {table}")[0][0] == 1


def test_unresolved_crash_receipt_blocks_a_new_delivery_and_concurrent_work(h, r):
    import threading
    subject = "tessera:clustering:run:clustering-run"
    h.sql('INSERT INTO job_deliveries ("taskId", subject, status, "startedAt") VALUES (\'crashed\', :key, \'running\', now())', key=subject)
    assert run_delivery(h._engine, r, subject, "new", lambda: pytest.fail("repeated unknown paid work")) is None
    with h._engine.connect() as owner:
        owner.execute(text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), {"key": "other"})
        started = threading.Event()
        thread = threading.Thread(target=lambda: run_delivery(h._engine, r, "other", "concurrent", started.set))
        thread.start()
        assert not started.wait(0.2)
        owner.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": "other"})
        assert started.wait(5)
        thread.join(5)


def test_the_heartbeat_renews_the_running_key_while_work_runs(h, r, monkeypatch, caplog):
    import threading
    import time

    import tessera.jobs as jobs

    class FastEvent(threading.Event):
        def wait(self, timeout=None):  # the ten-second heartbeat, in milliseconds
            return super().wait(0.02)

    monkeypatch.setattr(jobs, "Event", FastEvent)
    key = "tessera:clustering:run:clustering-run"
    r.set(key, "owner", ex=5)
    with caplog.at_level(logging.ERROR, logger="tessera.jobs"):
        run_delivery(h._engine, r, key, "owner", lambda: time.sleep(0.2))
    assert r.ttl(key) > 5
    assert "worker lease renewal failed" not in caplog.text


def test_a_caught_provider_timeout_still_blocks_future_paid_work(h, r):
    import httpx
    from tessera.lib.openai_compatible import post_json_with_retry

    def unknown(_request):
        raise httpx.ReadTimeout("provider accepted request but response never arrived")

    def work():
        with httpx.Client(transport=httpx.MockTransport(unknown)) as client:
            with pytest.raises(httpx.ReadTimeout):
                post_json_with_retry(client, "https://provider.example/chat/completions", "fake", {}, "naming")

    run_delivery(h._engine, r, "paid", "timeout", work)
    assert h.sql('SELECT status FROM job_deliveries WHERE "taskId" = \'timeout\'') == [("unknown",)]
    assert run_delivery(h._engine, r, "paid", "later", lambda: pytest.fail("blind paid repeat")) is None


def test_a_clustering_pass_after_an_embedding_timeout_runs_and_embeds_what_is_missing(h, r):
    """The Preview, 2026-12-28: one slow embedding answer left the receipt `unknown`, and no Story was made for 19 hours."""
    import httpx
    from tessera.clustering.run import ClusteringDeps, run_clustering
    from tessera.embeddings import MockEmbeddingProvider, OpenAIEmbeddingProvider

    publisher = h.sql("INSERT INTO publishers (name, domain) VALUES ('Slow Wire', 'slow.example') RETURNING id")[0][0]
    h.sql('INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt") '
          "VALUES (:p, 'Flood', 'https://slow.example/a', 'The river rose.', 'feed_excerpt', now())", p=publisher)

    def slow(_request):
        raise httpx.ReadTimeout("the embedding host never answered")

    def one_pass(embedder):
        return lambda: run_clustering(h._engine, ClusteringDeps(embedder=embedder, namer=None))

    def missing():
        return h.sql("SELECT count(*) FROM articles WHERE embedding IS NULL AND url = 'https://slow.example/a'")[0][0]

    key = "tessera:clustering:run:clustering-run"
    with httpx.Client(transport=httpx.MockTransport(slow)) as client:
        run_delivery(h._engine, r, key, "slow", one_pass(OpenAIEmbeddingProvider("fake", "model", "https://provider.example/v1", client=client)))
    assert h.sql('SELECT status FROM clustering_runs ORDER BY "startedAt" DESC LIMIT 1') == [("failed",)] and missing() == 1
    assert h.sql("SELECT status FROM job_deliveries WHERE \"taskId\" = 'slow'") == [("completed",)]

    run_delivery(h._engine, r, key, "next", one_pass(MockEmbeddingProvider()))
    assert h.sql('SELECT status FROM clustering_runs ORDER BY "startedAt" DESC LIMIT 1') == [("succeeded",)] and missing() == 0


def test_a_transport_failure_before_the_request_left_does_not_block_paid_work(h, r):
    import httpx
    from tessera.lib.openai_compatible import post_json_with_retry

    def refused(_request):
        raise httpx.ConnectError("nothing listening")

    def work():
        with httpx.Client(transport=httpx.MockTransport(refused)) as client:
            with pytest.raises(httpx.ConnectError):
                post_json_with_retry(client, "https://provider.example/chat/completions", "fake", {}, "naming")

    run_delivery(h._engine, r, "paid", "refused", work)
    assert h.sql('SELECT status FROM job_deliveries WHERE "taskId" = \'refused\'') == [("completed",)]  # caught inside work, as in the timeout case, but not marked unknown
    assert run_delivery(h._engine, r, "paid", "later", lambda: "ran") == "ran"


def test_a_receipt_insert_that_fails_frees_the_redis_key(h, r):
    h.sql("INSERT INTO job_deliveries (\"taskId\", subject, status, \"startedAt\") VALUES ('taken', 'other', 'completed', now())")
    published = []
    with pytest.raises(Exception):  # noqa: B017  (the task id is already a receipt: a primary-key violation)
        publish_delivery(h._engine, r, "subject", "taken", 60, published.append)
    assert published == [] and r.exists("subject") == 0


def test_admin_history_reads_all_three_postgres_ledgers_with_workers_stopped(h, r):
    h.add_user("jobs_admin", role="admin")
    connector = add_connector(h)
    h.sql('INSERT INTO ingestion_runs ("connectorId", "connectorName", status, "startedAt") VALUES (:c, \'Dedupe feed\', \'succeeded\', now())', c=connector)
    h.sql('INSERT INTO clustering_runs (status, "startedAt") VALUES (\'succeeded\', now())')
    h.sql('INSERT INTO entity_resolution_runs (status, "startedAt") VALUES (\'succeeded\', now())')
    response = h.client.get("/api/v1/dashboard/admin", headers=h.headers("jobs_admin"))
    assert response.status_code == 200
    data = response.json()
    assert [len(data[key]) for key in ("ingestionRuns", "clusteringRuns", "entityResolutionRuns")] == [1, 1, 1]
    assert [r.llen(q) for q in ("ingestion", "clustering", "graph")] == [0, 0, 0]


@pytest.mark.parametrize("family", ["ingestion", "clustering", "graph"])
def test_killing_and_restarting_a_real_worker_never_repeats_partial_work(h, redis_url, r, family, tmp_path):
    import os
    import signal
    import subprocess
    import sys
    import threading
    from pathlib import Path
    app = make_celery_app(redis_url)
    connector = add_connector(h)
    payload, task, key = a_run(family)
    if family == "ingestion":
        payload, key = {"connectorId": connector}, f"tessera:ingestion:run:{connector}"
    table, blocked = {"ingestion": ("ingestion_runs", "articles"), "clustering": ("clustering_runs", "articles"),
                      "graph": ("entity_resolution_runs", "gkg_annotations")}[family]
    args = [] if payload is None else [payload]
    JobQueue(PIPELINE[family], app, r, h._engine).enqueue_run(payload)
    task_id = r.get(key).decode()
    command = [sys.executable, str(Path(__file__).parent / "fixtures/jobs_worker.py"),
               h._engine.url.render_as_string(hide_password=False), redis_url, family]
    done = threading.Event()
    with (tmp_path / "worker.log").open("w") as output:
        with h._engine.connect() as blocker:
            blocker.execute(text(f"LOCK TABLE {blocked} IN ACCESS EXCLUSIVE MODE"))
            worker = subprocess.Popen(command, stdout=output, stderr=output, start_new_session=True)
            try:
                for _ in range(150):
                    if h.sql(f"SELECT count(*) FROM {table} WHERE status = 'running'")[0][0]:
                        break
                    assert worker.poll() is None, (tmp_path / "worker.log").read_text()
                    done.wait(0.1)
                assert h.sql(f"SELECT count(*) FROM {table} WHERE status = 'running'")[0][0] == 1
            finally:
                os.killpg(worker.pid, signal.SIGKILL)
                worker.wait(timeout=10)
            blocker.rollback()
        assert h.sql("SELECT status FROM job_deliveries") == [("running",)]
        r.flushdb()  # crash plus lost broker state
        app.send_task(task, args=args, queue=family, task_id=task_id)
        app.send_task(task, args=args, queue=family, task_id="new-after-crash")
        worker = subprocess.Popen(command, stdout=output, stderr=output, start_new_session=True)
        try:
            for _ in range(150):
                if r.llen(family) == 0:
                    break
                done.wait(0.1)
            done.wait(0.5)
            assert worker.poll() is None, (tmp_path / "worker.log").read_text()
            assert r.llen(family) == 0
        finally:
            os.killpg(worker.pid, signal.SIGTERM)
            worker.wait(timeout=15)
    assert h.sql(f"SELECT count(*) FROM {table}")[0][0] == 1
    assert h.sql("SELECT status FROM job_deliveries") == [("running",)]


def test_real_redis_restart_invalidates_beat_and_preserves_queued_dedupe(h):
    import threading
    import socket
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.wait_strategies import LogMessageWaitStrategy
    with socket.socket() as port:
        port.bind(("127.0.0.1", 0))
        host_port = port.getsockname()[1]
    with DockerContainer("redis:7-alpine").with_bind_ports(6379, host_port).with_command("redis-server --save '' --appendonly no").waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as container:
        url = f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"
        client = Redis.from_url(url)
        app = make_celery_app(url)
        scheduler = BeatScheduler(app=app)
        queue = JobQueue(CLUSTERING, app, client, h._engine)
        assert queue.enqueue_run()
        container.get_wrapped_container().restart(timeout=1)
        done = threading.Event()
        for _ in range(100):
            try:
                if client.ping():
                    break
            except RedisConnectionError:
                pass
            done.wait(0.1)
        assert client.ping()
        with pytest.raises(RuntimeError, match="lost"):
            scheduler.tick()
        scheduler.close()
        assert queue.enqueue_run() is False
        assert client.llen("clustering") == 0
        assert h.sql("SELECT status FROM job_deliveries") == [("queued",)]


@pytest.mark.parametrize("queue", ["ingestion", "clustering", "graph"])
def test_leftover_bullmq_schedules_block_startup(r, queue):
    r.zadd(f"bull:{queue}:repeat", {"tick": 1})
    with pytest.raises(RuntimeError, match="BullMQ"):
        refuse_bullmq_schedules(r)


# --- the dedupe every pipeline shares (BullMQ's `jobId` rule as one Redis key per run subject) ---------------------------------

@pytest.mark.parametrize("family", FAMILIES)
def test_a_second_press_while_the_first_is_queued_adds_no_job(h, redis_url, r, family):
    payload, task, key = a_run(family)
    queue = JobQueue(PIPELINE[family], make_celery_app(redis_url), r, h._engine)
    assert queue.enqueue_run(payload) is True
    assert queue.enqueue_run(payload) is False
    [message] = [json.loads(m) for m in r.lrange(family, 0, -1)]
    assert message["headers"]["task"] == task
    assert json.loads(base64.b64decode(message["body"]))[0] == ([] if payload is None else [payload])
    assert r.get(key).decode() == message["headers"]["id"]
    assert r.ttl(key) > 24 * 3600  # a queued job holds its id for as long as it waits, like BullMQ's job id


@pytest.mark.parametrize("family", FAMILIES)
def test_a_worker_taking_the_job_shortens_the_expiry_and_only_the_owner_can_free_it(h, redis_url, r, family, caplog):
    caplog.set_level(logging.INFO, logger="tessera")
    payload, task, key = a_run(family)
    queue = JobQueue(PIPELINE[family], make_celery_app(redis_url), r, h._engine)
    queue.enqueue_run(payload)
    task_id = r.get(key).decode()
    ttls = []
    run_holding_lock(PIPELINE[family], r, key, "an-older-job", lambda: ttls.append(r.ttl(key)))  # a late finish of an earlier job
    assert ttls[0] > 24 * 3600 and r.ttl(key) > 24 * 3600

    def fail():
        ttls.append(r.ttl(key))
        raise RuntimeError("engine gone")

    with pytest.raises(RuntimeError, match="engine gone"):
        run_holding_lock(PIPELINE[family], r, key, task_id, fail)
    assert 0 < ttls[1] <= RUNNING_TTL_SECONDS == 3600  # a killed worker cannot hold the id for the queued week
    assert r.exists(key) == 0  # a job that raises still frees its own id
    h.sql("UPDATE job_deliveries SET status = 'completed'")  # what the worker's run_delivery does when the job ends
    assert queue.enqueue_run(payload) is True and r.llen(family) == 2
    events = [(e.name, e.getMessage(), e.jobId, e.jobName, getattr(e, "error", None)) for e in caplog.records if e.getMessage().startswith("job.")]
    assert all(e.durationMs >= 0 for e in caplog.records if e.getMessage().startswith("job."))
    assert events == ([] if family == "ingestion" else [  # ingestion logs neither event
        (f"tessera.{family}", "job.completed", "an-older-job", task, None), (f"tessera.{family}", "job.failed", task_id, task, "engine gone")])


@pytest.mark.parametrize("family", FAMILIES)
def test_a_publish_that_fails_leaves_an_unknown_receipt_that_blocks_a_second_press(h, r, family):
    payload, _, _ = a_run(family)
    broken = JobQueue(PIPELINE[family], make_celery_app("redis://127.0.0.1:1/0"), r, h._engine)  # nothing listens on port 1
    with pytest.raises(Exception):  # noqa: B017  (kombu wraps the refused connection)
        broken.enqueue_run(payload)
    assert h.sql("SELECT status FROM job_deliveries") == [("unknown",)]  # the broker may have taken it: an operator reconciles
    assert broken.enqueue_run(payload) is False


@pytest.mark.parametrize("family,table", [("clustering", "clustering_runs"), ("graph", "entity_resolution_runs")])
def test_the_tick_enqueues_through_the_same_lock_so_a_press_on_the_hour_is_not_a_second_run(h, redis_url, r, family, table):
    _, _, key = a_run(family)
    queue = JobQueue(PIPELINE[family], make_celery_app(redis_url), r, h._engine)
    context = SimpleNamespace(queue=queue)
    assert queue.enqueue_run() is True
    assert enqueue_one_run(context) is False
    assert r.llen(family) == 1
    assert h.sql(f"SELECT count(*) FROM {table}")[0][0] == 0  # the tick only enqueues
    r.delete(key)
    h.sql("UPDATE job_deliveries SET status = 'completed'")  # what the worker's run_delivery does when the job ends
    assert enqueue_one_run(context) is True and r.llen(family) == 2
    assert enqueue_one_run(context) is False  # and a second tick on the hour is not a second run either
