"""The ingestion tick and the GDELT retention prune (S01-20, #139). Ports of "GDELT retention" and the tick tests of the
reference's `backend/tests/ingestion.test.ts`. Whether the prune removes the *same rows* as the reference is proven on a clone
by `parity/test_gdelt_retention.py`; these tests pin each rule of the DELETE on its own."""

import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from tessera.celery_app import INGESTION_QUEUE
from tessera.cli import main
from tessera.ingestion import tasks
from tessera.graph.config import PASS_OR_PRUNE_LOCK_SQL
from tessera.ingestion.retention import prune_expired_gdelt_articles
from tessera.ingestion.tasks import WorkerContext, handle_tick
from tessera.ingestion.run_connector import RunConnectorDeps
from tessera.jobs import INGESTION, JobQueue
from tessera.settings import Settings
from tests.test_ingestion_run import World, world  # noqa: F401


class FakeQueue:
    def __init__(self):
        self.enqueued: list[uuid.UUID] = []

    def enqueue_run(self, payload):
        self.enqueued.append(uuid.UUID(payload["connectorId"]))  # a string, so the payload stays JSON
        return True


DEFAULT_RETENTION_DAYS = Settings.model_fields["retention_window_days"].default


def context(world: World, queue=None, retention_window_days=DEFAULT_RETENTION_DAYS) -> WorkerContext:  # noqa: F811
    return WorkerContext(
        engine=world.engine, queue=queue or FakeQueue(), deps=RunConnectorDeps(), retention_window_days=retention_window_days,
    )


def days_ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


# A minute either side of the boundary, so the assertion is about the boundary and not about how long the test took to run.
EXPIRED = lambda: days_ago(DEFAULT_RETENTION_DAYS) - timedelta(minutes=1)  # noqa: E731
INSIDE = lambda: days_ago(DEFAULT_RETENTION_DAYS) + timedelta(minutes=1)  # noqa: E731


class Rows:
    """Articles stored at a chosen `createdAt`, the axis retention reads."""

    def __init__(self, world: World):  # noqa: F811
        self.world = world
        self.publisher = world.publisher("retention.example", "Retention Example")

    def stored(self, connector, stored_at: datetime, mode="metadata_only", **columns) -> uuid.UUID:
        id_ = self.world.sql(
            'INSERT INTO articles ("publisherId", "discoveredByConnectorId", title, url, "analysisText", "analysisTextMode", "publishedAt", "createdAt") '
            "VALUES (:p, :c, :t, :u, :x, :m, :at, :at) RETURNING id",
            p=self.publisher, c=None if connector is None else connector.id, t=f"Reporting {uuid.uuid4()}", u=f"https://retention.example/{uuid.uuid4()}",
            x=None if mode == "metadata_only" else "The excerpt a feed carried.", m=mode, at=stored_at,
        )[0][0]
        for column, value in columns.items():
            self.world.sql(f'UPDATE articles SET "{column}" = :v WHERE id = :i', v=value, i=id_)
        return id_

    def held(self) -> list[uuid.UUID]:
        return [r[0] for r in self.world.sql("SELECT id FROM articles")]


@pytest.fixture
def rows(world):  # noqa: F811
    return Rows(world)


def prune(world):  # noqa: F811
    return prune_expired_gdelt_articles(world.engine, DEFAULT_RETENTION_DAYS)


def test_the_prune_honors_an_explicit_window(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    three_days_old = rows.stored(gkg, days_ago(3))

    assert prune_expired_gdelt_articles(world.engine, 7) == 0
    assert rows.held() == [three_days_old]

    assert prune_expired_gdelt_articles(world.engine, 2) == 1
    assert rows.held() == []


def test_removes_gkg_rows_past_the_seven_day_boundary_and_keeps_the_ones_inside_it(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    aged, fresh = rows.stored(gkg, EXPIRED()), rows.stored(gkg, INSIDE())
    # The bulk of the bytes are the occurrences, which go with the Article (ON DELETE CASCADE) rather than being left orphaned.
    world.sql('INSERT INTO gkg_annotations ("articleId", kind, "surfaceName", "charOffset") VALUES (:a, \'person\', \'Mark Carney\', 12)', a=aged)

    assert prune(world) == 1

    assert rows.held() == [fresh]
    assert world.sql('SELECT count(*) FROM gkg_annotations WHERE "articleId" = :a', a=aged)[0][0] == 0


def test_removes_expired_doc_rows_on_the_same_terms(world, rows):  # noqa: F811
    doc = world.connector(kind="gdelt_doc", endpoint="https://api.example/doc?query=x")
    rows.stored(doc, EXPIRED())
    fresh = rows.stored(doc, INSIDE())
    assert prune(world) == 1
    assert rows.held() == [fresh]


def test_still_ages_out_firehose_rows_whose_connector_an_admin_deleted(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    orphaned, fresh = rows.stored(gkg, EXPIRED()), rows.stored(gkg, INSIDE())
    world.sql("DELETE FROM ingestion_connectors WHERE id = :i", i=gkg.id)
    assert world.sql('SELECT "discoveredByConnectorId" FROM articles WHERE id = :i', i=orphaned)[0][0] is None

    assert prune(world) == 1

    assert rows.held() == [fresh]  # the horizon still governs the orphans: the fresh one is inside it


def test_keeps_a_freshly_stored_row_that_reports_on_something_older_than_the_horizon(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    old = rows.stored(gkg, INSIDE(), publishedAt=days_ago(400))
    assert prune(world) == 0
    assert rows.held() == [old]


def test_never_removes_rss_discovered_reporting_enriched_text_or_the_curated_corpus(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    rss = world.connector(endpoint="https://retention.example/feed.xml")
    feed_discovered = rows.stored(rss, days_ago(90), "feed_excerpt")
    enriched = rows.stored(gkg, days_ago(90), "feed_excerpt")  # a GKG row an RSS feed later gave an excerpt to: the rung saves it
    metadata_only_by_rss = rows.stored(rss, days_ago(90))  # old and text-free, but not discovered by a GDELT connector
    seeded = rows.stored(None, days_ago(90), "manual_fixture")  # seeded fixtures were discovered by nothing at all (ADR-0007)

    assert prune(world) == 0

    assert sorted(rows.held()) == sorted([feed_discovered, enriched, metadata_only_by_rss, seeded])


def test_declines_to_delete_a_row_a_story_or_a_frozen_analysis_has_taken_hold_of(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    clustered, pending, cited, loose = (rows.stored(gkg, EXPIRED()) for _ in range(4))
    story = world.sql(
        "INSERT INTO stories (slug, title, summary, category, \"firstSeenAt\", \"lastSeenAt\") VALUES (:s, 'A Story', 'x', 'technology', now(), now()) RETURNING id",
        s=f"retention-story-{uuid.uuid4()}",
    )[0][0]
    # An accepted member and a pending-review proposal both carry a storyId, which is the rule: neither is pruned.
    world.sql('UPDATE articles SET "storyId" = :s, "storyAssignmentStatus" = \'auto_accepted\' WHERE id = :i', s=story, i=clustered)
    world.sql('UPDATE articles SET "storyId" = :s, "storyAssignmentStatus" = \'pending_review\', "storyAssignmentScore" = 0.5 WHERE id = :i', s=story, i=pending)
    # What must outlive the window is whatever a generation cited, because a Brief keeps rendering that run's claims.
    evidence_set = world.sql(
        "INSERT INTO evidence_sets (\"storyId\", \"contentHash\", \"articleCount\", \"distinctPublisherCount\") VALUES (:s, :h, 1, 1) RETURNING id",
        s=story, h=f"retention-{uuid.uuid4()}",
    )[0][0]
    world.sql(
        'INSERT INTO evidence_set_articles ("evidenceSetId", "articleId", "evidenceId", "articleContentHash", "sourceRank", "selectionReason", "includedExcerptSnapshot", '
        '"titleSnapshot", "urlSnapshot", "publishedAtSnapshot", "analysisTextModeSnapshot", "publisherIdSnapshot", "publisherNameSnapshot", "publisherDomainSnapshot") '
        "VALUES (:e, :a, 'A1', :h, 1, 'centroid_rank', 'cited', 'Cited', 'https://retention.example/cited', now(), 'metadata_only', :p, 'Retention Example', 'retention.example')",
        e=evidence_set, a=cited, h=f"retention-{uuid.uuid4()}", p=rows.publisher,
    )

    assert prune(world) == 1

    assert sorted(rows.held()) == sorted([clustered, pending, cited])
    assert loose not in rows.held()


def test_the_cutoff_is_seven_days_to_the_millisecond_and_takes_an_injected_clock(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    now = datetime(2026, 11, 12, 12, 0, 0, 999_999, tzinfo=UTC)
    on_the_line = rows.stored(gkg, datetime(2026, 11, 5, 12, 0, 0, 999_000, tzinfo=UTC))  # exactly the cutoff, truncated to ms: kept (`<`)
    just_before = rows.stored(gkg, datetime(2026, 11, 5, 12, 0, 0, 998_000, tzinfo=UTC))
    assert prune_expired_gdelt_articles(world.engine, 7, now) == 1
    assert rows.held() == [on_the_line] and just_before not in rows.held()


# --- the tick ----------------------------------------------------------------------------------------------------------------

def test_the_tick_fans_out_to_the_enabled_connectors_and_no_others_and_runs_nothing_itself(world):  # noqa: F811
    live = world.connector(endpoint="http://127.0.0.1:1/feed.xml")
    paused = world.connector(endpoint="http://127.0.0.1:1/feed.xml", enabled=False)
    queue = FakeQueue()

    enqueued, _ = handle_tick(context(world, queue))

    assert enqueued == 1 and queue.enqueued == [live.id] and paused.id not in queue.enqueued
    # A tick enqueues; if it ran the fleet itself, the per-connector dedupe would stop deduplicating.
    assert world.sql('SELECT count(*) FROM ingestion_runs WHERE "connectorId" = :c', c=live.id)[0][0] == 0


def test_the_tick_ages_rows_out_alongside_enqueueing_the_fleet(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    rows.stored(gkg, EXPIRED())
    queue = FakeQueue()

    assert handle_tick(context(world, queue)) == (1, 1)

    assert rows.held() == [] and queue.enqueued == [gkg.id]


def test_a_prune_that_raises_cannot_hold_the_fleet_up(world, monkeypatch):  # noqa: F811
    live = world.connector(endpoint="http://127.0.0.1:1/feed.xml")
    queue = FakeQueue()
    monkeypatch.setattr(tasks, "prune_expired_gdelt_articles", lambda _engine, _days: (_ for _ in ()).throw(RuntimeError("lock timeout")))

    with pytest.raises(RuntimeError, match="lock timeout"):
        handle_tick(context(world, queue))

    assert queue.enqueued == [live.id]  # enqueued first: the fleet runs, the tick job fails and is logged


def test_a_tick_with_no_connectors_still_prunes(world, rows):  # noqa: F811
    assert handle_tick(context(world)) == (0, 0)


def test_the_tick_uses_the_configured_retention_window(world, rows):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    rows.stored(gkg, days_ago(3))

    assert handle_tick(context(world, retention_window_days=2)) == (1, 1)
    assert rows.held() == []


def test_the_prune_command_refuses_the_reference_database_and_prunes_a_clone_without_redis(world, rows, tmp_path, monkeypatch, capsys):  # noqa: F811
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://x.example/lastupdate.txt")
    rows.stored(gkg, days_ago(3))
    monkeypatch.chdir(tmp_path)  # Settings must not read the developer's real server/.env.
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/unreachable")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:1/tessera")
    monkeypatch.delenv("TESSERA_ALLOW_REFERENCE", raising=False)

    assert main(["prune"]) == 1
    assert "refusing to touch the database named 'tessera'" in capsys.readouterr().err

    monkeypatch.setenv("DATABASE_URL", world.engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("RETENTION_WINDOW_DAYS", "2")
    with world.engine.begin() as conn:  # as a graph pass holds it
        conn.execute(text(f"SELECT pg_advisory_xact_lock({PASS_OR_PRUNE_LOCK_SQL})"))
        assert main(["prune"]) == 1 and "a graph pass is running" in capsys.readouterr().err
    assert main(["prune"]) == 0
    assert capsys.readouterr().out == "pruned 1 Articles stored more than 2 days ago\n"
    assert rows.held() == []


# --- publishing it by hand ---------------------------------------------------------------------------------------------------

class FakeCelery:
    def __init__(self):
        self.sent = []

    def send_task(self, name, args, queue, task_id):
        self.sent.append((name, args, queue, task_id))


def test_enqueue_tick_publishes_one_task_on_the_ingestion_queue_without_a_lock():
    celery = FakeCelery()
    q = JobQueue(INGESTION, celery, SimpleNamespace(), SimpleNamespace())  # no Redis: a tick takes no dedupe key

    first, second = q.enqueue_tick(), q.enqueue_tick()

    assert [(s[0], s[1], s[2]) for s in celery.sent] == [(INGESTION.tick_task, [], INGESTION_QUEUE)] * 2
    assert first != second and INGESTION.tick_task == "ingestion.tick.v1"


# --- a real worker, over real Redis --------------------------------------------------------------------------------------------

def test_a_real_worker_executes_a_published_tick_runs_the_fanned_out_jobs_and_prunes(world, redis_url, rows):  # noqa: F811
    """The tick task, published the way `uv run tessera tick` publishes it, is consumed by a real Celery worker: the fan-out
    reaches the same worker as run jobs (concurrency 1), and the prune takes the aged row. Never Celery's eager mode."""
    import redis
    from celery.contrib.testing.worker import start_worker

    from tessera.celery_app import make_celery_app
    from tests.test_ingestion_gdelt_run import gkg_deps

    client = redis.from_url(redis_url)
    client.flushdb()
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://data.gdeltproject.org/gdeltv2/lastupdate.txt")
    aged = rows.stored(gkg, EXPIRED())
    celery = make_celery_app(redis_url)
    tasks.register_tasks(celery, WorkerContext(
        engine=world.engine, queue=JobQueue(INGESTION, celery, client, world.engine), deps=gkg_deps("20260830190000", {"20260830190000": "ok"}),
        retention_window_days=DEFAULT_RETENTION_DAYS,
    ))
    JobQueue(INGESTION, celery, client, world.engine).enqueue_tick()
    with start_worker(celery, queues=[INGESTION_QUEUE], pool="solo", perform_ping_check=False, loglevel="WARNING", shutdown_timeout=30):
        for _ in range(150):
            if world.sql("SELECT count(*) FROM ingestion_runs WHERE status = 'succeeded'")[0][0]:
                break
            time.sleep(0.2)
    assert [tuple(r) for r in world.sql('SELECT status, inserted FROM ingestion_runs')] == [("succeeded", 4)]  # the fanned-out run job ran
    assert aged not in rows.held() and len(rows.held()) == 4  # the aged row went, the four the run inserted stayed
    assert client.exists(f"tessera:ingestion:run:{gkg.id}") == 0  # and the connector's id was freed
    client.flushdb()
