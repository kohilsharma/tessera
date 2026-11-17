"""S01-23: one scheduling owner, tested at the Beat/worker/queue seams with real Redis."""

from datetime import UTC, datetime, timedelta

import pytest
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import text

from tessera.celery_app import make_celery_app
from tessera.jobs import BEAT_KEY, BeatScheduler, publish_delivery, refuse_bullmq_schedules, run_delivery
from tests.test_auth import h  # noqa: F401
from tests.test_ingestion_queue import FEED, add_connector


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
    import json
    app = make_celery_app(redis_url)
    now = datetime(2026, 11, 13, 9, 59, 59, tzinfo=UTC)
    monkeypatch.setattr(app, "now", lambda: now)
    scheduler = BeatScheduler(app=app)
    try:
        for seconds in range(7200):
            now += timedelta(seconds=1)
            while scheduler.tick() == 0:
                pass
        assert [r.llen(q) for q in ("ingestion", "clustering", "graph")] == [8, 2, 2]
        assert {datetime.fromisoformat(json.loads(message)["headers"]["id"].split(".v1:")[1]).minute
                for message in r.lrange("ingestion", 0, -1)} == {0, 15, 30, 45}
        assert all(datetime.fromisoformat(json.loads(message)["headers"]["id"].split(".v1:")[1]).minute == 5
                   for message in r.lrange("clustering", 0, -1))
        assert all(datetime.fromisoformat(json.loads(message)["headers"]["id"].split(".v1:")[1]).minute == 20
                   for message in r.lrange("graph", 0, -1))
    finally:
        scheduler.close()


def test_two_controlled_hours_execute_one_domain_run_per_interval(h, redis_url, r, monkeypatch):
    import base64
    import json
    from tessera.ingestion.queue import IngestionQueue
    from tessera.ingestion.tasks import WorkerContext as IngestionContext, register_tasks as ingestion_tasks
    from tessera.ingestion.run_connector import RunConnectorDeps
    from tessera.clustering.queue import ClusteringQueue
    from tessera.clustering.tasks import WorkerContext as ClusteringContext, register_tasks as clustering_tasks
    from tessera.graph.queue import GraphQueue
    from tessera.graph.tasks import WorkerContext as GraphContext, register_tasks as graph_tasks
    from tessera.settings import Settings

    add_connector(h)
    apps = {family: make_celery_app(redis_url) for family in ("ingestion", "clustering", "graph")}
    config = Settings(database_url="postgresql://unused", redis_url=redis_url, embedding_provider="mock", synthesis_provider="mock", _env_file=None)
    ingestion_tasks(apps["ingestion"], IngestionContext(h._engine, IngestionQueue(apps["ingestion"], r, h._engine), RunConnectorDeps(fetch_text=lambda _url: FEED.read_text())))
    clustering_tasks(apps["clustering"], ClusteringContext(h._engine, ClusteringQueue(apps["clustering"], r, h._engine), config))
    graph_tasks(apps["graph"], GraphContext(h._engine, GraphQueue(apps["graph"], r, h._engine), config))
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
    from tessera.ingestion.queue import IngestionQueue, TICK_TASK
    from tessera.ingestion.run_connector import RunConnectorDeps

    connector = add_connector(h)
    app = make_celery_app(redis_url)
    register_tasks(app, WorkerContext(h._engine, IngestionQueue(app, r, h._engine), RunConnectorDeps()))
    task_id = "ingestion.tick.v1:2026-11-13T10:00:00+00:00"
    app.tasks[TICK_TASK].apply(task_id=task_id, throw=True)
    assert r.llen("ingestion") == 1
    # The connector finished before a duplicate tick arrived; a replay must not enqueue a new invocation.
    h.sql("UPDATE job_deliveries SET status = 'completed' WHERE status = 'queued'")
    r.delete(f"tessera:ingestion:run:{connector}")
    app.tasks[TICK_TASK].apply(task_id=task_id, throw=True)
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
    from tessera.ingestion.queue import IngestionQueue, RUN_CONNECTOR_TASK, lock_key
    from tessera.ingestion.run_connector import RunConnectorDeps
    from tessera.ingestion.tasks import WorkerContext as IngestionContext, register_tasks as ingestion_tasks
    from tessera.clustering.queue import ClusteringQueue, RUN_TASK as CLUSTERING_TASK, LOCK_KEY as CLUSTERING_KEY
    from tessera.clustering.tasks import WorkerContext as ClusteringContext, register_tasks as clustering_tasks
    from tessera.graph.queue import GraphQueue, RUN_TASK as GRAPH_TASK, LOCK_KEY as GRAPH_KEY
    from tessera.graph.tasks import WorkerContext as GraphContext, register_tasks as graph_tasks
    from tessera.settings import Settings

    app = make_celery_app(redis_url)
    settings = Settings(database_url="postgresql://unused", redis_url=redis_url, embedding_provider="mock", synthesis_provider="mock", _env_file=None)
    if family == "ingestion":
        connector = add_connector(h)
        queue = IngestionQueue(app, r, h._engine)
        ingestion_tasks(app, IngestionContext(h._engine, queue, RunConnectorDeps(fetch_text=lambda _url: FEED.read_text())))
        queue.enqueue_connector_run(connector)
        task, args, key, table = RUN_CONNECTOR_TASK, [{"connectorId": connector}], lock_key(connector), "ingestion_runs"
    elif family == "clustering":
        queue = ClusteringQueue(app, r, h._engine)
        clustering_tasks(app, ClusteringContext(h._engine, queue, settings))
        queue.enqueue_run()
        task, args, key, table = CLUSTERING_TASK, [], CLUSTERING_KEY, "clustering_runs"
    else:
        queue = GraphQueue(app, r, h._engine)
        graph_tasks(app, GraphContext(h._engine, queue, settings))
        queue.enqueue_run()
        task, args, key, table = GRAPH_TASK, [], GRAPH_KEY, "entity_resolution_runs"
    task_id = r.get(key).decode()
    r.delete(key)
    if family == "ingestion":
        assert queue.enqueue_connector_run(connector) is False
    else:
        assert queue.enqueue_run() is False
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


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_a_caught_provider_timeout_still_blocks_future_paid_work(h, r, provider):
    import httpx
    from tessera.lib.openai_compatible import post_json_with_retry

    def unknown(_request):
        raise httpx.ReadTimeout("provider accepted request but response never arrived")

    def work():
        with httpx.Client(transport=httpx.MockTransport(unknown)) as client:
            with pytest.raises(httpx.ReadTimeout):
                if provider == "openai":
                    post_json_with_retry(client, "https://provider.example/chat/completions", "fake", {}, "naming")
                else:
                    from tessera.embeddings import GeminiEmbeddingProvider
                    GeminiEmbeddingProvider("fake", "model", client=client).embed_batch(["reporting"])

    run_delivery(h._engine, r, "paid", "timeout", work)
    assert h.sql('SELECT status FROM job_deliveries WHERE "taskId" = \'timeout\'') == [("unknown",)]
    assert run_delivery(h._engine, r, "paid", "later", lambda: pytest.fail("blind paid repeat")) is None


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
    from tessera.ingestion.queue import IngestionQueue, RUN_CONNECTOR_TASK, lock_key
    from tessera.clustering.queue import ClusteringQueue, RUN_TASK as CLUSTERING_TASK, LOCK_KEY as CLUSTERING_KEY
    from tessera.graph.queue import GraphQueue, RUN_TASK as GRAPH_TASK, LOCK_KEY as GRAPH_KEY

    app = make_celery_app(redis_url)
    connector = add_connector(h)
    if family == "ingestion":
        queue = IngestionQueue(app, r, h._engine)
        queue.enqueue_connector_run(connector)
        task, args, key, table, blocked = RUN_CONNECTOR_TASK, [{"connectorId": connector}], lock_key(connector), "ingestion_runs", "articles"
    elif family == "clustering":
        queue = ClusteringQueue(app, r, h._engine)
        queue.enqueue_run()
        task, args, key, table, blocked = CLUSTERING_TASK, [], CLUSTERING_KEY, "clustering_runs", "articles"
    else:
        queue = GraphQueue(app, r, h._engine)
        queue.enqueue_run()
        task, args, key, table, blocked = GRAPH_TASK, [], GRAPH_KEY, "entity_resolution_runs", "gkg_annotations"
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
    from tessera.clustering.queue import ClusteringQueue

    with socket.socket() as port:
        port.bind(("127.0.0.1", 0))
        host_port = port.getsockname()[1]
    with DockerContainer("redis:7-alpine").with_bind_ports(6379, host_port).with_command("redis-server --save '' --appendonly no").waiting_for(LogMessageWaitStrategy("Ready to accept connections")) as container:
        url = f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"
        client = Redis.from_url(url)
        app = make_celery_app(url)
        scheduler = BeatScheduler(app=app)
        queue = ClusteringQueue(app, client, h._engine)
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


def test_bullmq_drain_rehearsal_on_an_isolated_clone(h, redis_url, r, tmp_path):
    import json
    import os
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    env = {"PATH": os.environ["PATH"], "DATABASE_URL": h._engine.url.render_as_string(hide_password=False), "REDIS_URL": redis_url}
    subprocess.run(["node", str(root / "server/tests/fixtures/bullmq_backlog.cjs")], env=env, check=True, capture_output=True, text=True, timeout=30)
    h.sql('INSERT INTO clustering_runs (status, "startedAt") VALUES (\'running\', now())')
    script = str(root / "scripts/bullmq-jobs.cjs")
    inspected = subprocess.run(["node", script, "inspect"], env=env, check=True, capture_output=True, text=True, timeout=30)
    (tmp_path / "drain-before.jsonl").write_text(inspected.stdout)
    reports = [json.loads(line) for line in inspected.stdout.splitlines()]
    assert len(reports) == 3
    assert all({job["state"] for job in row["jobs"]} >= {"waiting", "active", "delayed"} for row in reports)
    assert any(job["candidates"] for job in reports[1]["jobs"])
    with pytest.raises(RuntimeError, match="BullMQ"):
        make_celery_app(redis_url).Worker(queues=["ingestion"], pool="solo", concurrency=1)
    subprocess.run(["node", script, "remove-schedules"], env=env, check=True, capture_output=True, text=True, timeout=30)
    refuse_bullmq_schedules(r)
    # Removing schedulers also removes their delayed ticks; inspect the remaining backlog before reconciling it.
    remaining = subprocess.run(["node", script, "inspect"], env=env, check=True, capture_output=True, text=True, timeout=30)
    reports = [json.loads(line) for line in remaining.stdout.splitlines()]
    for row in reports:
        for job in row["jobs"]:
            if job["state"] == "active":
                refused = subprocess.run(["node", script, "discard", row["queue"], job["id"]], env=env, capture_output=True, text=True, timeout=30)
                assert refused.returncode != 0  # the active lease is never forced open
                # Rehearse the operator's reconciliation after the killed clone worker: finish that job as failed.
                reconcile = "const {Queue}=require('./backend/node_modules/bullmq'); (async()=>{const q=new Queue(process.argv[1],{connection:{url:process.env.REDIS_URL}});const j=await q.getJob(process.argv[2]);await j.moveToFailed(new Error('operator reconciled abandoned clone work'),'rehearsal-lock',false);await q.close()})().catch(e=>{console.error(e);process.exitCode=1})"
                subprocess.run(["node", "-e", reconcile, row["queue"], job["id"]], cwd=root, env=env, check=True, capture_output=True, text=True, timeout=30)
            subprocess.run(["node", script, "discard", row["queue"], job["id"]], env=env, check=True, capture_output=True, text=True, timeout=30)
    after = subprocess.run(["node", script, "inspect"], env=env, check=True, capture_output=True, text=True, timeout=30)
    (tmp_path / "drain-after.jsonl").write_text(after.stdout)
    assert all(not row["schedules"] and not row["jobs"] for row in map(json.loads, after.stdout.splitlines()))
    scheduler = BeatScheduler(app=make_celery_app(redis_url))
    scheduler.close()


@pytest.mark.parametrize(
    ("opt_in", "database", "redis", "refusal"),
    [
        ("", "/tessera", "redis://localhost:1", "TESSERA_ALLOW_REFERENCE=1"),
        ("1", "/tessera?host=elsewhere", "reference", "routing parameters"),
        ("", "/tessera_clone", "reference", "Refusing the reference Redis"),
        ("1", "/tessera_clone", "reference", "Pair the reference database"),
        ("1", "/tessera", "redis://localhost:1", "Pair the reference database"),
        ("", "/tessera_clone", "reference/", "Refusing the reference Redis"),
    ],
)
def test_bullmq_script_reference_opt_in_refusals(opt_in, database, redis, refusal):
    """S01-27's opt-in admits only the reference pair; every refusal fires before any connection."""
    import os
    import subprocess
    from pathlib import Path

    from dotenv import dotenv_values

    root = Path(__file__).resolve().parents[2]
    reference_redis = dotenv_values(root / "backend/.env")["REDIS_URL"]
    env = {"PATH": os.environ["PATH"], "TESSERA_ALLOW_REFERENCE": opt_in, "DATABASE_URL": f"postgres://u:p@localhost:1{database}",
           "REDIS_URL": reference_redis + redis.removeprefix("reference") if redis.startswith("reference") else redis}
    run = subprocess.run(["node", str(root / "scripts/bullmq-jobs.cjs"), "inspect"], env=env, capture_output=True, text=True, timeout=30)
    assert run.returncode == 1
    assert refusal in run.stderr


@pytest.mark.parametrize("queue", ["ingestion", "clustering", "graph"])
def test_leftover_bullmq_schedules_block_startup(r, queue):
    r.zadd(f"bull:{queue}:repeat", {"tick": 1})
    with pytest.raises(RuntimeError, match="BullMQ"):
        refuse_bullmq_schedules(r)
