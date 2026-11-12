"""`run_connector` over RSS, Atom and Readability extraction (S01-19, #138). Ports of the matching groups of
`backend/tests/ingestion.test.ts`; the expected numbers are theirs. Feeds and pages are committed captures served from disk,
so nothing here touches the network."""

import dataclasses
import json
import time
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from tessera.db.engine import to_sqlalchemy_url
from tessera.ingestion.run_connector import MAX_EXTRACTION_ATTEMPTS, ConnectorRow, RunConnectorDeps, run_connector


@pytest.fixture(autouse=True)
def utc_zone(monkeypatch):
    """A date with no zone is read in the local zone by `new Date()` and by `parse_date`; the TS fixtures were recorded under UTC."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()

FIXTURES = Path(__file__).parent / "fixtures" / "ingestion"
NPR_URL = "https://www.npr.org/2026/08/30/nx-s1-5949254/lake-ontario-america-doug-ford-trump-sign-google"


def feed(name: str):
    return lambda _url: (FIXTURES / "rss" / name).read_text(encoding="utf-8")


def page(name: str) -> str:
    return (FIXTURES / "readability" / name).read_text(encoding="utf-8")


def no_feed(_url: str) -> str:
    raise AssertionError("extraction must not fetch a feed")


def failing_fetch(_url: str) -> str:
    raise RuntimeError("getaddrinfo ENOTFOUND feed.invalid")


class World(SimpleNamespace):
    def sql(self, statement: str, **params):
        with self.engine.begin() as conn:
            result = conn.execute(text(statement), params)
            return result.all() if result.returns_rows else None

    def connector(self, kind="rss", endpoint="https://feed.example/feed.xml", enabled=True, full_text=False) -> ConnectorRow:
        self.n += 1
        row = self.sql(
            'INSERT INTO ingestion_connectors (name, kind, endpoint, enabled, "feedProvidesFullText") '
            "VALUES (:n, :k, :e, :en, :f) RETURNING id",
            n=f"Test {kind} {self.n}", k=kind, e=endpoint, en=enabled, f=full_text if kind == "rss" else None,
        )[0][0]
        return ConnectorRow(row, f"Test {kind} {self.n}", kind, endpoint, full_text if kind == "rss" else None, enabled)

    def run(self, connector, fetch_text=None, fetch_page=None):
        deps = RunConnectorDeps(fetch_text=fetch_text or no_feed, fetch_page=fetch_page or (lambda _u: (_ for _ in ()).throw(AssertionError("no page fetch"))))
        return run_connector(self.engine, connector, deps)

    def publisher(self, domain, name="Pub", terms_class=None) -> uuid.UUID:
        return self.sql(
            'INSERT INTO publishers (name, domain, "termsClass") VALUES (:n, :d, COALESCE(:t, \'licensed\')) RETURNING id',
            n=name, d=domain, t=terms_class,
        )[0][0]

    def article(self, publisher, title, url, mode="feed_excerpt", body="body", published="2026-08-30T12:00:00Z", connector=None):
        return self.sql(
            'INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "discoveredByConnectorId") '
            "VALUES (:p, :t, :u, :b, :m, :d, :c) RETURNING id",
            p=publisher, t=title, u=url, b=body, m=mode, d=published, c=connector.id if connector else None,
        )[0][0]

    def articles(self, **where):
        clause = " AND ".join(f'"{k}" = :{k}' for k in where) or "true"
        return [dict(r._mapping) for r in self.sql(f"SELECT * FROM articles WHERE {clause} ORDER BY url", **where)]


@pytest.fixture
def world(migrated_database: URL):
    engine = create_engine(to_sqlalchemy_url(migrated_database))
    w = World(engine=engine, n=0)
    yield w
    # Every discovered item ends in exactly one counter, for every run the suite persists and not only those a test checked.
    offenders = w.sql('SELECT id FROM ingestion_runs WHERE inserted + enriched + duplicate + "rejectedByPolicy" + failed <> discovered')
    engine.dispose()
    assert offenders == []


def sums_to_discovered(run) -> bool:
    return run.inserted + run.enriched + run.duplicate + run.rejectedByPolicy + run.failed == run.discovered


def test_real_reporting_lands_as_unclustered_articles_and_creates_its_publisher(world):
    connector = world.connector(endpoint="https://npr.example/feed.xml")
    run = world.run(connector, feed("npr-world.xml"))

    assert (run.status, run.discovered, run.inserted, run.failed) == ("succeeded", 3, 3, 0)
    assert sums_to_discovered(run) and run.completedAt is not None
    assert run.cursor == "Sun, 30 Aug 2026 11:23:58 -0400"  # RSS's nearest thing to a cursor
    assert run.connectorId == connector.id and run.connectorName == connector.name

    articles = world.articles(discoveredByConnectorId=connector.id)
    assert len(articles) == 3
    publishers = world.sql("SELECT name, domain, \"termsClass\", leaning, \"leaningSource\" FROM publishers")
    assert [tuple(p) for p in publishers] == [("NPR Topics: World", "npr.org", "licensed", "lean_left", "allsides")]
    for article in articles:
        assert article["storyId"] is None and article["analysisTextMode"] == "feed_excerpt"
    lake = next(a for a in articles if "Lake Ontario" in a["title"])
    assert "<" not in lake["analysisText"] and "npr-rss-pixel" not in lake["analysisText"]
    assert "Ontario Premier Doug Ford" in lake["analysisText"]
    assert "Trump's" in lake["title"]  # `&apos;` decoded, not stored raw


def test_a_rerun_over_unchanged_source_inserts_nothing_and_counts_duplicates(world):
    connector = world.connector()
    assert world.run(connector, feed("bbc-world.xml")).inserted == 3
    second = world.run(connector, feed("bbc-world.xml"))
    assert (second.status, second.discovered, second.inserted, second.duplicate) == ("succeeded", 3, 0, 3)
    assert sums_to_discovered(second) and len(world.articles()) == 3


ATOM = """
  <feed xmlns="http://www.w3.org/2005/Atom">
    <title>Atom News</title>
    <updated>2026-10-18T12:00:00Z</updated>
    <entry>
      <title>Atom reporting</title>
      <link rel="self" href="feed.xml" />
      <link rel="alternate" href="stories/1?utm_source=feed" />
      <published>2026-10-17T12:00:00Z</published>
      <summary type="html">&lt;p&gt;Readable &amp;amp; useful.&lt;/p&gt;</summary>
    </entry>
  </feed>"""


def test_atom_entries_ingest_and_keep_canonical_identity_on_a_rerun(world):
    connector = world.connector(endpoint="https://atom.example/feed.xml")
    first, second = world.run(connector, lambda _u: ATOM), world.run(connector, lambda _u: ATOM)
    assert first.inserted == 1 and first.cursor == "2026-10-18T12:00:00Z"
    assert (second.inserted, second.duplicate) == (0, 1)
    [article] = world.articles(discoveredByConnectorId=connector.id)
    assert article["url"] == "https://atom.example/stories/1"
    assert article["analysisText"] == "Readable & useful."


def test_cross_connector_sightings_with_nothing_new_are_duplicates(world):
    one, two = world.connector(endpoint="https://bbc-one.example/feed.xml"), world.connector(endpoint="https://bbc-two.example/feed.xml")
    assert world.run(one, feed("bbc-world.xml")).inserted == 3
    for run in (world.run(two, feed("bbc-world.xml")), world.run(two, feed("bbc-world.xml"))):
        assert (run.inserted, run.enriched, run.duplicate) == (0, 0, 3) and sums_to_discovered(run)
    assert len(world.articles()) == 3


def test_a_metadata_only_article_is_enriched_when_another_connector_brings_excerpt_text(world):
    source, rss = world.connector(endpoint="https://metadata.example/feed.xml"), world.connector(endpoint="https://bbc.example/feed.xml")
    publisher = world.publisher("bbc.co.uk", "BBC News")
    held = world.article(publisher, "Iceland votes against restarting EU membership talks", "https://www.bbc.co.uk/news/articles/c70le8ed1plo",
                         mode="metadata_only", body=None, published="2026-08-30T14:45:05Z", connector=source)
    world.sql('UPDATE articles SET "storyId" = NULL WHERE id = :id', id=held)

    run = world.run(rss, feed("bbc-world.xml"))

    assert (run.inserted, run.enriched, run.duplicate) == (2, 1, 0)
    [enriched] = world.articles(id=held)
    assert enriched["analysisTextMode"] == "feed_excerpt" and "Broadcaster RUV reports" in enriched["analysisText"]
    assert enriched["discoveredByConnectorId"] == source.id  # the first sighting keeps credit
    # The run-scoped attribution the drill-down reads: one row, for this run and this article.
    assert [tuple(r) for r in world.sql('SELECT "runId", "articleId" FROM ingestion_run_enrichments')] == [(run.id, held)]


def test_enrichment_clears_the_vector_and_a_pending_proposal_it_invalidates(world):
    rss = world.connector()
    publisher = world.publisher("bbc.co.uk", "BBC News")
    story = world.sql(
        'INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt") VALUES (\'s\', \'S\', \'world\', now(), now()) RETURNING id'
    )[0][0]
    held = world.article(publisher, "Iceland votes against restarting EU membership talks", "https://www.bbc.co.uk/news/articles/c70le8ed1plo",
                         mode="metadata_only", body=None, published="2026-08-30T14:45:05Z")
    world.sql(
        "UPDATE articles SET \"storyId\" = :s, \"storyAssignmentStatus\" = 'pending_review', \"storyAssignmentScore\" = 0.5, "
        "embedding = CAST(:v AS vector) WHERE id = :id",
        s=story, id=held, v="[" + ",".join(["0.1"] * 1024) + "]",
    )
    world.run(rss, feed("bbc-world.xml"))
    [row] = world.sql('SELECT "storyId", "storyAssignmentStatus", "storyAssignmentScore", embedding IS NULL FROM articles WHERE id = :id', id=held)
    assert tuple(row) == (None, None, None, True)


def test_one_concurrent_enrichment_of_the_same_url_is_counted_once(world):
    concurrency = 8
    source = world.connector(endpoint="https://metadata-race.example/feed.xml")
    connectors = [world.connector(endpoint=f"https://enrichment-race-{i}.example/feed.xml") for i in range(concurrency)]
    publisher = world.publisher("race.example", "Race News")
    world.article(publisher, "Original metadata title", "https://race.example/shared-report", mode="metadata_only", body=None, connector=source)
    barrier = threading.Barrier(concurrency)

    def fetch(index):
        def go(_url):
            barrier.wait(timeout=30)
            return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>Race News</title><item><title>Variant {index}</title>'
                    f"<link>https://race.example/shared-report</link><pubDate>{(datetime(2026, 8, 30, tzinfo=UTC) + timedelta(days=index)).strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate>"
                    f"<description>Excerpt {index}.</description></item></channel></rss>")
        return go

    done: list = [None] * concurrency
    def work(i):
        done[i] = world.run(connectors[i], fetch(i))
    threads = [threading.Thread(target=work, args=(i,)) for i in range(concurrency)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert sum(r.enriched for r in done) == 1
    assert sum(r.duplicate for r in done) == concurrency - 1
    assert sum(r.failed for r in done) == 0
    assert len(world.articles()) == 1


def test_the_canonical_url_is_stored_so_a_tracked_link_is_not_a_second_article(world):
    connector = world.connector()
    world.run(connector, feed("bbc-world.xml"))
    urls = [a["url"] for a in world.articles(discoveredByConnectorId=connector.id)]
    assert "https://www.bbc.co.uk/news/articles/c70le8ed1plo" in urls
    assert all("at_medium" not in u for u in urls)


def test_the_same_reporting_at_a_different_url_is_a_duplicate(world):
    connector = world.connector()
    publisher = world.publisher("bbc.co.uk", "BBC News")
    world.article(publisher, "Iceland Votes Against Restarting EU Membership Talks!", "https://bbc.co.uk/news/world-europe-99999999",
                  body="Broadcaster RUV reports the result.", published="2026-08-30T09:00:00Z")
    run = world.run(connector, feed("bbc-world.xml"))
    assert (run.discovered, run.inserted, run.duplicate) == (3, 2, 1) and sums_to_discovered(run)


def test_concurrent_different_url_duplicates_are_rejected_atomically(world):
    concurrency = 8
    connectors = [world.connector(endpoint=f"https://concurrent-{i}.example/feed.xml") for i in range(concurrency)]
    barrier = threading.Barrier(concurrency)

    def fetch(index):
        def go(_url):
            barrier.wait(timeout=30)
            return ('<?xml version="1.0"?><rss version="2.0"><channel><title>Concurrent News</title><item><title>One shared report</title>'
                    f"<link>https://concurrent.example/report-{index}</link><pubDate>Sun, 30 Aug 2026 12:00:00 GMT</pubDate>"
                    "<description>Shared report text.</description></item></channel></rss>")
        return go

    done: list = [None] * concurrency
    def work(i):
        done[i] = world.run(connectors[i], fetch(i))
    threads = [threading.Thread(target=work, args=(i,)) for i in range(concurrency)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert sum(r.inserted for r in done) == 1
    assert sum(r.duplicate for r in done) == concurrency - 1
    assert sum(r.failed for r in done) == 0
    assert len(world.articles()) == 1


def test_a_weaker_sighting_never_degrades_text_already_held(world):
    connector = world.connector()
    publisher = world.publisher("bbc-held.co.uk", "BBC Held")
    held = world.article(publisher, "Iceland votes against restarting EU membership talks", "https://www.bbc.co.uk/news/articles/c70le8ed1plo",
                         mode="licensed_full_text", body="The licensed full text we already hold.", published="2026-08-30T14:45:05Z")
    run = world.run(connector, feed("bbc-world.xml"))
    assert (run.duplicate, run.enriched) == (1, 0)
    [after] = world.articles(id=held)
    assert (after["analysisTextMode"], after["analysisText"], after["discoveredByConnectorId"]) == (
        "licensed_full_text", "The licensed full text we already hold.", None)


def test_a_metadata_only_publishers_reporting_is_kept(world):
    connector = world.connector()
    world.publisher("bbc.co.uk", "BBC News", terms_class="open_metadata")
    run = world.run(connector, feed("bbc-world.xml"))
    assert (run.status, run.discovered, run.inserted, run.rejectedByPolicy, run.failed) == ("succeeded", 3, 3, 0, 0)
    articles = world.articles()
    assert len(articles) == 3 and all(a["analysisTextMode"] == "feed_excerpt" and a["analysisText"] is not None for a in articles)


def test_a_malformed_item_fails_the_item_and_not_the_run_and_says_why(world):
    run = world.run(world.connector(), feed("bbc-world-malformed.xml"))
    assert (run.status, run.discovered, run.inserted, run.failed) == ("succeeded", 3, 1, 2) and sums_to_discovered(run)
    assert "no parseable date" in run.errorSummary and "not an absolute http(s) URL" in run.errorSummary


def test_a_feed_with_more_entity_references_than_the_parsers_default_cap_still_ingests(world):
    run = world.run(world.connector(endpoint="https://www.theguardian.com/world/rss"), feed("guardian-world.xml"))
    assert (run.status, run.errorSummary, run.discovered, run.inserted, run.failed) == ("succeeded", None, 45, 45, 0)
    assert all(not any(e in a["title"] for e in ("&amp;", "&#8217;", "&#x27;", "&quot;")) for a in world.articles())
    assert {p[0] for p in world.sql("SELECT domain FROM publishers")} == {"theguardian.com"}


def test_two_runs_racing_on_the_same_feed_lose_nothing(world):
    connector = world.connector()
    done: list = [None, None]
    barrier = threading.Barrier(2)

    def fetch(_url):
        barrier.wait(timeout=30)
        return (FIXTURES / "rss" / "bbc-world.xml").read_text(encoding="utf-8")

    def work(i):
        done[i] = world.run(connector, fetch)
    threads = [threading.Thread(target=work, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert [r.status for r in done] == ["succeeded", "succeeded"]
    assert all(sums_to_discovered(r) for r in done)
    assert len(world.articles()) == 3
    assert done[0].inserted + done[1].inserted == 3 and done[0].failed + done[1].failed == 0


def test_an_unreachable_feed_is_a_failed_run_with_its_reason(world):
    run = world.run(world.connector(), failing_fetch)
    assert (run.status, run.discovered) == ("failed", 0)
    assert "ENOTFOUND" in run.errorSummary and run.completedAt is not None


def test_a_disabled_connector_does_not_run_and_records_nothing(world):
    connector = world.connector(enabled=False)
    assert world.run(connector, feed("bbc-world.xml")) is None
    assert world.sql("SELECT count(*) FROM ingestion_runs")[0][0] == 0 and world.articles() == []


def test_a_gdelt_connector_whose_lastupdate_cannot_be_fetched_is_a_failed_run_with_its_reason(world):
    run = world.run(world.connector(kind="gdelt_gkg", endpoint="http://data.example/lastupdate.txt"), failing_fetch)
    assert (run.status, run.discovered) == ("failed", 0) and "ENOTFOUND" in run.errorSummary


def test_run_timestamps_have_millisecond_precision(world):
    run = world.run(world.connector(), feed("bbc-world.xml"))
    assert run.startedAt.microsecond % 1000 == 0 and run.completedAt.microsecond % 1000 == 0
    assert run.startedAt.tzinfo is not None and run.startedAt <= run.completedAt <= datetime.now(UTC)


# --- Readability extraction ---------------------------------------------------------------------------------------------

def test_extraction_replaces_a_teaser_with_the_pages_body_and_counts_the_pages_that_refuse(world):
    assert world.run(world.connector(endpoint="https://feeds.npr.org/1004/rss.xml"), feed("npr-world.xml")).inserted == 3
    [before] = world.articles(url=NPR_URL)
    assert before["analysisTextMode"] == "feed_excerpt"

    run = world.run(
        world.connector(kind="readability", endpoint="internal:readability"), no_feed,
        lambda url: page("npr-lake-ontario.html" if url == NPR_URL else "bot-challenge.html"),
    )

    assert (run.status, run.discovered, run.enriched, run.failed, run.inserted) == ("succeeded", 3, 1, 2, 0)
    assert sums_to_discovered(run) and run.cursor is None and "no readable body" in run.errorSummary
    [after] = world.articles(id=before["id"])
    assert after["analysisTextMode"] == "api_content"
    assert len(after["analysisText"]) > 10 * len(before["analysisText"])
    assert "the rest of the world will always call it Lake Ontario" in after["analysisText"]
    assert len(world.articles()) == 3 and after["storyId"] is None
    assert (after["url"], after["title"]) == (before["url"], before["title"])
    refused = world.articles(analysisTextMode="feed_excerpt")
    assert len(refused) == 2 and all(a["analysisText"] is not None for a in refused)
    # The extraction is Enrichment: it is attributed to this run, and the drill-down reads that row.
    assert [r[0] for r in world.sql('SELECT "articleId" FROM ingestion_run_enrichments WHERE "runId" = :r', r=run.id)] == [before["id"]]


def test_extraction_caps_attempts_per_run_and_never_refetches_a_page_it_tried(world):
    rss = world.connector(endpoint="https://example.test/feed.xml")
    publisher = world.publisher("example.test", "Example")
    backlog = MAX_EXTRACTION_ATTEMPTS + 5
    for i in range(backlog):
        world.article(publisher, f"Teased story {i}", f"https://example.test/story-{i}", body="A one-line teaser.", connector=rss)
    connector = world.connector(kind="readability", endpoint="internal:readability")
    fetched: list[str] = []

    def refuse(url):
        fetched.append(url)
        raise RuntimeError("responded 403")

    first = world.run(connector, no_feed, refuse)
    assert (first.status, first.discovered, first.failed) == ("succeeded", MAX_EXTRACTION_ATTEMPTS, MAX_EXTRACTION_ATTEMPTS)
    assert "extraction failed for https://example.test/story-" in first.errorSummary and "responded 403" in first.errorSummary
    assert f"hit the {MAX_EXTRACTION_ATTEMPTS}-page cap" in first.errorSummary
    assert world.run(connector, no_feed, refuse).discovered == backlog - MAX_EXTRACTION_ATTEMPTS
    assert world.run(connector, no_feed, refuse).discovered == 0
    assert len(fetched) == backlog and len(set(fetched)) == backlog
    assert len(world.articles(analysisTextMode="feed_excerpt")) == backlog


def test_extraction_leaves_alone_the_articles_whose_page_it_has_no_business_reading(world):
    feed_full = world.connector(endpoint="https://full.example/feed.xml", full_text=True)
    feed_teaser = world.connector(endpoint="https://teaser.example/feed.xml")
    gkg = world.connector(kind="gdelt_gkg", endpoint="http://data.example/lastupdate.txt")
    syndicated = world.publisher("syndicated.example", "Syndicated", terms_class="syndicated_excerpt")
    plain = world.publisher("plain.example", "Plain")
    world.article(plain, "Full-text feed", "https://plain.example/full", connector=feed_full)
    world.article(plain, "Metadata only", "https://plain.example/meta", mode="metadata_only", body=None, connector=gkg)
    world.article(plain, "Already stronger", "https://plain.example/api", mode="api_content", connector=feed_teaser)
    world.article(syndicated, "Syndicated excerpt only", "https://syndicated.example/a", connector=feed_teaser)
    world.article(plain, "Orphan", "https://plain.example/orphan", connector=None)
    world.sql("""INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "discoveredByConnectorId", "extractionAttemptedAt")
                 VALUES (:p, 'Tried', 'https://plain.example/tried', 'x', 'feed_excerpt', now(), :c, now())""", p=plain, c=feed_teaser.id)
    candidate = world.article(plain, "Candidate", "https://plain.example/candidate", connector=feed_teaser)

    seen: list[str] = []
    run = world.run(world.connector(kind="readability", endpoint="internal:readability"), no_feed,
                    lambda url: (seen.append(url), page("bot-challenge.html"))[1])

    assert seen == ["https://plain.example/candidate"] and run.discovered == 1
    assert world.articles(id=candidate)[0]["extractionAttemptedAt"] is not None


def test_extraction_declines_a_body_no_longer_than_the_excerpt_it_would_replace(world):
    rss = world.connector(endpoint="https://plain.example/feed.xml")
    publisher = world.publisher("plain.example", "Plain")
    held = "x" * 20_000  # longer than any extractable page body, so the swap would be a loss
    id_ = world.article(publisher, "Long excerpt", "https://plain.example/long", body=held, connector=rss)
    run = world.run(world.connector(kind="readability", endpoint="internal:readability"), no_feed, lambda _u: page("npr-lake-ontario.html"))
    assert (run.failed, run.enriched) == (1, 0) and "body no longer than the excerpt held for https://plain.example/long" in run.errorSummary
    assert world.articles(id=id_)[0]["analysisText"] == held


def test_extraction_marks_the_attempt_even_when_the_page_cannot_be_fetched(world):
    rss = world.connector(endpoint="https://plain.example/feed.xml")
    id_ = world.article(world.publisher("plain.example", "Plain"), "T", "https://plain.example/t", connector=rss)

    def hang(_url):
        raise TimeoutError("The operation was aborted due to timeout")

    run = world.run(world.connector(kind="readability", endpoint="internal:readability"), no_feed, hang)
    assert run.failed == 1 and "aborted due to timeout" in run.errorSummary
    assert world.articles(id=id_)[0]["extractionAttemptedAt"] is not None


def test_a_missing_extract_install_fails_the_run_without_using_up_the_candidates(world, monkeypatch, tmp_path):
    monkeypatch.setattr("tessera.ingestion.readability.CLI", tmp_path / "readability.mjs")  # a folder with no node_modules
    rss = world.connector(endpoint="https://plain.example/feed.xml")
    id_ = world.article(world.publisher("plain.example", "Plain"), "T", "https://plain.example/t", connector=rss)
    run = world.run(world.connector(kind="readability", endpoint="internal:readability"), no_feed, lambda _u: pytest.fail("no page fetch"))
    assert run.status == "failed" and "node_modules is missing" in run.errorSummary
    assert world.articles(id=id_)[0]["extractionAttemptedAt"] is None


def test_an_unreadable_page_fails_the_item_with_readabilitys_message(world):
    rss = world.connector(endpoint="https://plain.example/feed.xml")
    world.article(world.publisher("plain.example", "Plain"), "T", "https://plain.example/t", connector=rss)
    run = world.run(world.connector(kind="readability", endpoint="internal:readability"), no_feed, lambda _u: "")
    assert run.failed == 1
    assert "extraction failed for https://plain.example/t: First argument to Readability constructor should be a document object." in run.errorSummary


# --- the reference's rows -----------------------------------------------------------------------------------------------

def test_the_same_feeds_leave_the_same_rows_as_the_reference(world):
    """`tests/ts/ingestion_runs.ts` ran these steps through the TypeScript `runConnector`; its Articles, Publishers, runs and
    enrichments are the expectation. Ids, creation times and the run's own clocks are the only columns left out."""
    recorded = json.loads((Path(__file__).parent / "fixtures" / "ts_ingestion_runs.json").read_text(encoding="utf-8"))
    connectors = {}
    for step in recorded["steps"]:
        for seed in step.get("seed", []):
            world.sql("INSERT INTO publishers (name, domain) VALUES (:n, :d) ON CONFLICT (domain) DO NOTHING", n="Seeded " + seed["domain"], d=seed["domain"])
            world.sql(
                'INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt") '
                "SELECT id, :t, :u, :x, :m, '2026-08-30T00:00:00Z' FROM publishers WHERE domain = :d",
                t=seed["title"], u=seed["url"], x=seed["text"], m=seed["mode"], d=seed["domain"],
            )
        name = step["connector"]
        if name not in connectors:
            slug = "".join(c if c.isalnum() else "-" for c in name).lower()
            connectors[name] = world.connector(endpoint=f"https://feed.example/{slug}.xml", full_text=step.get("feedProvidesFullText", False))
            world.sql("UPDATE ingestion_connectors SET name = :n WHERE id = :i", n=name, i=connectors[name].id)
            connectors[name] = dataclasses.replace(connectors[name], name=name)
        elif "feedProvidesFullText" in step:
            world.sql('UPDATE ingestion_connectors SET "feedProvidesFullText" = :f WHERE id = :i', f=step["feedProvidesFullText"], i=connectors[name].id)
            connectors[name] = dataclasses.replace(connectors[name], feedProvidesFullText=step["feedProvidesFullText"])
        world.run(connectors[name], feed(step["feed"]))

    def rows(statement):
        return [dict(r._mapping) for r in world.sql(statement)]

    def iso(value):
        return None if value is None else value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"

    got_articles = [
        {**row, "publishedAt": iso(row["publishedAt"]), "extractionAttemptedAt": row["extractionAttemptedAt"] is not None, "storyId": None if row["storyId"] is None else str(row["storyId"])}
        for row in rows(
            """SELECT a.url, a.title, a."analysisText", a."analysisTextMode", a."publishedAt", a.tone, a."storyId", a."extractionAttemptedAt",
                      p.domain AS "publisherDomain", c.name AS "connectorName"
                 FROM articles a JOIN publishers p ON p.id = a."publisherId" LEFT JOIN ingestion_connectors c ON c.id = a."discoveredByConnectorId" ORDER BY a.url"""
        )
    ]
    expected = recorded["rows"]
    assert got_articles == [{k: v for k, v in row.items() if k != "runStartedAt"} for row in expected["articles"]]
    assert rows('SELECT name, domain, "termsClass", leaning, "leaningSource" FROM publishers ORDER BY domain') == expected["publishers"]
    assert rows(
        'SELECT "connectorName", status, discovered, inserted, enriched, duplicate, "rejectedByPolicy", failed, "errorSummary", cursor FROM ingestion_runs ORDER BY "startedAt", id'
    ) == expected["runs"]
    assert rows(
        'SELECT r."connectorName", a.url FROM ingestion_run_enrichments e JOIN ingestion_runs r ON r.id = e."runId" JOIN articles a ON a.id = e."articleId" ORDER BY r."startedAt", a.url'
    ) == expected["enrichments"]
