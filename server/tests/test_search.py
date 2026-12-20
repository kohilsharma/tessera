"""Search, the search timeline and the Story timeline (S01-11, #130).

Ports of `backend/tests/search.test.ts` and the timeline parts of `stories.test.ts`; expected values are
theirs. Fixture vectors come from the Mock, which `test_embeddings.py` holds equal to the TS Mock.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tessera.embeddings import MockEmbeddingProvider, to_vector_literal
from tessera.lib.cache import Cache
from tessera.timeline import build_timeline, to_lanes
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_readers import Corpus, get

SEMANTIC_QUERY = "quantum computing"
MOCK = MockEmbeddingProvider()


class Fixture(SimpleNamespace):
    pass


@pytest.fixture
def world(h):  # noqa: F811
    h.add_user("user_s", role="student")
    c = Corpus(h)

    def embed(article_id, text_value):
        h.sql('UPDATE articles SET embedding = CAST(:v AS vector) WHERE id = :id', v=to_vector_literal(MOCK.embed(text_value)), id=article_id)

    def story(slug, title, summary, category, first):
        return str(h.sql(
            'INSERT INTO stories (slug, title, summary, category, "firstSeenAt", "lastSeenAt") VALUES (:s, :t, :m, :c, :f, :f) RETURNING id',
            s=slug, t=title, m=summary, c=category, f=first,
        )[0][0])

    def article(story_id, title, body, mode, published, status="auto_accepted"):
        a = c.article(pub, story_id, status=status, mode=mode, text=body, published=published, title=title)
        embed(a, f"{title}\n{body}")
        return a

    pub = c.publisher("publisher-a.example", name="Publisher A")
    f = Fixture(h=h, publisher=pub, story=story, article=article, embed=embed)
    f.tech = story("story-quantum", "Story Quantum", "Quantum computing coverage.", "technology", "2026-01-01T00:00:00Z")
    f.quantum = article(f.tech, "Quantum computers reach a new milestone", "Researchers report a breakthrough in quantum computing error correction.", "manual_fixture", "2026-01-01T00:00:00Z")
    embed(f.quantum, SEMANTIC_QUERY)
    f.internal = article(f.tech, "Quantum computing licensed deep-dive", "Licensed body text about quantum computing that must never leave the API.", "api_content", "2026-01-02T00:00:00Z")
    biz = story("story-markets", "Story Markets", None, "business", "2026-02-01T00:00:00Z")
    f.markets = article(biz, "Markets rally on earnings", "Stock markets rallied after strong quarterly earnings reports.", "manual_fixture", "2026-02-01T00:00:00Z")
    nebula = story("story-nebula", "Story Nebula", "Distant nebula imagery stuns astronomers.", "science", "2026-03-01T00:00:00Z")
    f.nebula = article(nebula, "Space telescope captures new deep-field photo", "The telescope captured unprecedented detail in a distant galaxy cluster.", "manual_fixture", "2026-03-01T00:00:00Z")
    trade = story("story-trade", "Story Trade", "Tariff policy and supply chains.", "business", "2026-04-01T00:00:00Z")
    f.semantic_only = article(trade, "Supply chains adjust to new tariffs", "Importers redraw logistics routes after the latest tariff schedule.", "manual_fixture", "2026-04-01T00:00:00Z")
    embed(f.semantic_only, SEMANTIC_QUERY)
    return f


def ids(body, key="items"):
    return [row["id"] for row in body[key]]


# --- accepted membership (written first) --------------------------------------------------------

def test_a_pending_assignment_appears_in_no_search_or_timeline_result(world):
    s = world.story("story-pending", "Zeppelin pending", "Zeppelin coverage under review.", "world", "2026-06-01T00:00:00Z")
    proposed = world.article(s, "Zeppelin, merely proposed", "A zeppelin proposal awaiting review.", "manual_fixture", "2026-06-01T00:00:00Z", status="pending_review")
    world.embed(proposed, "zeppelin")  # a semantic hit at distance 0, so only membership can keep it out
    for path in ("/search", "/search/timeline"):
        body = get(world.h, path, q="zeppelin").json()
        assert body["total"] == 0
        assert proposed not in str(body)
    timeline = get(world.h, f"/stories/{s}/timeline").json()
    assert timeline["points"] == [] and timeline["volume"] == []


def test_the_story_timeline_leaves_a_pending_proposal_off_the_axis_and_carries_completed_events(h):  # noqa: F811
    h.add_user("user_s")
    c = Corpus(h)
    a, b = c.publisher("publisher-a.example", name="Publisher A"), c.publisher("publisher-b.example", name="Publisher B")
    s = c.story("Timeline")
    c.article(a, s, title="Timeline, first report", published="2026-02-01T00:00:00Z")
    c.article(b, s, title="Timeline, second report", published="2026-02-05T00:00:00Z")
    c.article(a, s, status="pending_review", title="Timeline, merely proposed", published="2026-02-03T00:00:00Z")
    es = h.sql(
        'INSERT INTO evidence_sets ("storyId", "contentHash", "articleCount", "distinctPublisherCount", "dataMode", "createdAt") '
        "VALUES (:s, 'h', 2, 2, 'manual_fixture', '2026-02-05T06:00:00Z') RETURNING id", s=s,
    )[0][0]
    for status, done in (("completed", "2026-02-05T07:00:00Z"), ("failed", "2026-02-05T08:00:00Z")):
        h.sql(
            'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt", "failureCode", "failureMessage") '
            "VALUES (:s, :e, 'student_context', 'test', :st, 'mock', 'mock', :d, :d, :fc, :fm)", s=s, e=es, st=status, d=done,
            fc=None if status == "completed" else "provider_error", fm=None if status == "completed" else "boom",
        )
    res = get(h, f"/stories/{s}/timeline")
    assert res.status_code == 200
    body = res.json()
    assert [p["title"] for p in body["points"]] == ["Timeline, first report", "Timeline, second report"]
    assert body["points"][0]["publisher"]["name"] == "Publisher A" and "analysisText" not in body["points"][0]
    assert body["granularity"] == "day"
    assert [v["count"] for v in body["volume"]] == [1, 0, 0, 0, 1]
    assert [(e["kind"], e["at"]) for e in body["events"]] == [
        ("evidence_frozen", "2026-02-05T06:00:00.000Z"),
        ("analysis_completed", "2026-02-05T07:00:00.000Z"),
    ]
    assert body["events"][0]["articleCount"] == 2 and body["events"][1]["lens"] == "student_context"


def test_the_story_timeline_is_401_signed_out_and_404_for_an_unknown_or_malformed_id(world):
    assert get(world.h, f"/stories/{world.tech}/timeline", sub=None).status_code == 401
    for bad in ("00000000-0000-0000-0000-000000000000", "not-a-uuid"):
        res = get(world.h, f"/stories/{bad}/timeline")
        assert (res.status_code, res.json()) == (404, {"error": "Story not found"})


# --- /search ------------------------------------------------------------------------------------

def test_search_ranks_by_fused_score_and_fuses_a_semantic_only_hit(world):
    body = get(world.h, "/search", q=SEMANTIC_QUERY).json()
    scores = [row["score"] for row in body["items"]]
    assert scores == sorted(scores, reverse=True)
    by_id = dict(zip(ids(body), scores, strict=True))
    assert world.semantic_only in by_id and by_id[world.quantum] > by_id[world.semantic_only]
    assert ids(get(world.h, "/search", q="tariffs logistics").json()) == [world.semantic_only]


def test_search_matches_story_text_and_serves_no_body_text(world):
    assert ids(get(world.h, "/search", q="nebula").json())[0] == world.nebula
    body = get(world.h, "/search", q="quantum computing licensed").json()
    row = next(r for r in body["items"] if r["id"] == world.internal)
    assert row["analysisTextMode"] == "api_content" and "analysisText" not in row
    assert row["story"] == {"id": world.tech, "slug": "story-quantum", "title": "Story Quantum"}
    assert "must never leave the API" not in str(body) and "error correction" not in str(body)


@pytest.mark.parametrize("query", ["\u0085", "\x1c"])
def test_python_only_whitespace_does_not_turn_a_query_into_all_reporting(world, query):
    world.h.client.app.state.embedder = Counting(fail=True)
    for path, key in (("/search", "items"), ("/search/timeline", "points")):
        response = get(world.h, path, q=query)
        assert response.status_code == 200
        assert response.json()["total"] == 0 and response.json()[key] == []


def test_search_filters_sorts_and_pages_the_fused_set(world):
    h = world.h
    assert world.quantum not in ids(get(h, "/search", q=SEMANTIC_QUERY, category="business").json())
    assert ids(get(h, "/search", q=SEMANTIC_QUERY, dateFrom="2026-01-02", dateTo="2026-01-02").json()) == [world.internal]
    asc = get(h, "/search", q=SEMANTIC_QUERY, sort="publishedAt:asc").json()
    assert ids(asc) == [world.quantum, world.internal, world.semantic_only] and asc["total"] == 3
    page2 = get(h, "/search", q=SEMANTIC_QUERY, sort="publishedAt:asc", pageSize="1", page="2").json()
    assert (ids(page2), page2["total"], page2["totalPages"]) == ([world.internal], 3, 3)
    past = get(h, "/search", q=SEMANTIC_QUERY, pageSize="1", page="99").json()
    assert (past["items"], past["total"], past["totalPages"]) == ([], 3, 3)
    for query in ({"q": "zzzzqqq nonexistentterm"}, {"q": SEMANTIC_QUERY, "category": "sports"}):
        assert get(h, "/search", **query).json() == {"items": [], "page": 1, "pageSize": 20, "total": 0, "totalPages": 1}


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ({}, "q is required"),
        ({"q": "  "}, "q is required"),
        ({"q": "quantum", "category": "not-a-real-category"}, "category must be one of: politics, business, technology, science, health, world, sports, entertainment"),
        ({"q": "quantum", "dateFrom": "2026-01-04", "dateTo": "2026-01-02"}, "dateFrom must not be after dateTo"),
        ({"q": "quantum", "sort": "title:asc"}, "sort field must be one of: relevance, publishedAt"),
        ({"q": "quantum", "pageSize": "51"}, "pageSize must be at most 50"),
        ({"ticker": "not a ticker!"}, "ticker must be a valid Ticker"),
        ({"q": "quantum", "ticker": ""}, "ticker must be a valid Ticker"),
    ],
)
def test_search_input_errors_are_the_references(world, query, error):
    res = get(world.h, "/search", **query)
    assert (res.status_code, res.json()) == (422, {"error": error})


def test_search_is_401_signed_out(world):
    assert get(world.h, "/search", sub=None, q="quantum").status_code == 401
    assert get(world.h, "/search/timeline", sub=None, q="quantum").status_code == 401


def test_the_ticker_filter_stands_in_for_q_and_excludes_a_pending_only_mention(world):
    h = world.h
    h.sql("INSERT INTO entities (kind, \"canonicalName\", \"normalizedName\", ticker) VALUES ('organization', 'Apple', 'apple', 'AAPL')")
    accepted_story = world.story("story-apple-accepted", "Apple ships the thing", None, "technology", "2026-07-01T00:00:00Z")
    pending_story = world.story("story-apple-pending", "Apple maybe", None, "technology", "2026-07-02T00:00:00Z")
    accepted = world.article(accepted_story, "Apple ships the thing", "Apple announced a shipment.", "manual_fixture", "2026-07-01T00:00:00Z")
    pending = world.article(pending_story, "Apple maybe", "A proposal awaiting review.", "manual_fixture", "2026-07-02T00:00:00Z", status="pending_review")
    for article_id in (accepted, pending):
        h.sql('INSERT INTO gkg_annotations ("articleId", kind, "surfaceName", "charOffset") VALUES (:a, \'organization\', \'Apple\', 0)', a=article_id)
    body = get(h, "/search", ticker=" aapl ").json()
    assert body["total"] == 1 and body["items"][0]["story"]["id"] == accepted_story


# --- the query-embedding cache ------------------------------------------------------------------

class Counting:
    def __init__(self, fail=False):
        self.calls, self.fail = 0, fail

    def embed(self, text_value, kind="passage"):
        self.calls += 1
        if self.fail:
            raise RuntimeError("429 rate limited")
        return MOCK.embed(text_value)


class BrokenRedis:
    def get(self, *_a, **_k):
        raise ConnectionError("redis down")

    set = delete = get


def test_a_repeated_query_embeds_once_and_a_failed_embed_degrades_to_lexical(world):
    app = world.h.client.app
    app.state.embedder = counting = Counting()
    first = get(world.h, "/search", q=SEMANTIC_QUERY).json()
    assert get(world.h, "/search", q=SEMANTIC_QUERY).json() == first and counting.calls == 1
    get(world.h, "/search", q="nebula imagery")
    assert counting.calls == 2

    app.state.embedder = failing = Counting(fail=True)
    app.state.cache = Cache(None)  # the cached vector would otherwise answer the semantic half
    for _ in range(2):  # a failure is not cached: each request tries the provider again
        degraded = ids(get(world.h, "/search", q=SEMANTIC_QUERY).json())
        assert world.quantum in degraded and world.semantic_only not in degraded
    assert failing.calls == 2


def test_a_cache_failure_falls_back_to_postgres(world):
    app = world.h.client.app
    app.state.embedder = counting = Counting()
    healthy = get(world.h, "/search", q=SEMANTIC_QUERY).json()
    app.state.cache = Cache(BrokenRedis())  # type: ignore[arg-type]
    for _ in range(2):
        assert get(world.h, "/search", q=SEMANTIC_QUERY).json() == healthy
    assert counting.calls == 3  # every read misses, and nothing is served stale or broken


def test_cache_keys_are_prefixed_away_from_the_references(world):
    app = world.h.client.app
    get(world.h, "/search", q=SEMANTIC_QUERY)
    keys = [k.decode() for k in app.state.cache.client.keys("*query-embedding*")]
    assert keys and all(k.startswith("tessera-server:query-embedding:v1:") for k in keys)


def test_a_hexadecimal_cache_ttl_expires_the_query_embedding_after_sixteen_seconds(world):
    app = world.h.client.app
    app.state.settings.search_embedding_cache_ttl_seconds = "0x10"
    get(world.h, "/search", q=SEMANTIC_QUERY)
    [key] = app.state.cache.client.keys("*query-embedding*")
    assert 0 < app.state.cache.client.ttl(key) <= 16


# --- /search/timeline ---------------------------------------------------------------------------

def test_the_search_timeline_lays_matches_on_one_axis_with_a_lane_per_story(world):
    body = get(world.h, "/search/timeline", q=SEMANTIC_QUERY).json()
    assert ids(body, "points") == [world.quantum, world.internal, world.semantic_only]
    assert (body["from"], body["to"], body["events"], body["total"]) == ("2026-01-01T00:00:00.000Z", "2026-04-01T00:00:00.000Z", [], 3)
    assert [lane["story"]["slug"] for lane in body["lanes"]] == ["story-quantum", "story-trade"]
    assert all(len(lane["volume"]) == len(body["volume"]) for lane in body["lanes"])
    assert sum(body["lanes"][0]["volume"]) == 2
    assert list(body) == ["from", "to", "granularity", "points", "events", "volume", "total", "lanes"]


def test_the_search_timeline_ignores_the_lists_vocabulary_and_caps_its_own_page_size(world):
    h = world.h
    plain = get(h, "/search/timeline", q=SEMANTIC_QUERY).json()
    assert get(h, "/search/timeline", q=SEMANTIC_QUERY, sort="publishedAt:asc", page="3", pageSize="50").json() == plain
    assert get(h, "/search/timeline", q=SEMANTIC_QUERY, pageSize="200").status_code == 200
    assert get(h, "/search/timeline", q=SEMANTIC_QUERY, pageSize="201").json() == {"error": "pageSize must be at most 200"}
    assert get(h, "/search", q=SEMANTIC_QUERY, pageSize="200").status_code == 422
    narrowed = get(h, "/search/timeline", q=SEMANTIC_QUERY, dateFrom="2026-01-02", dateTo="2026-01-02").json()
    assert (ids(narrowed, "points"), len(narrowed["lanes"]), narrowed["total"]) == ([world.internal], 1, 1)
    empty = get(h, "/search/timeline", q="zzzzqqq nonexistentterm").json()
    assert empty == {"from": None, "to": None, "granularity": "day", "points": [], "events": [], "volume": [], "total": 0, "lanes": []}
    assert get(h, "/search/timeline", q="  ").json() == {"error": "q is required"}


# --- the seam, pure -----------------------------------------------------------------------------

def point(pid, published, story="story-1"):
    article = SimpleNamespace(
        id=pid, storyId=story, title=f"Article {pid}", url=f"https://publisher-a.example/{pid}",
        publishedAt=datetime.fromisoformat(published), analysisTextMode="manual_fixture",
    )
    return article, SimpleNamespace(id="pub-1", name="Publisher A", domain="publisher-a.example")


def d(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def test_build_timeline_buckets_like_the_reference():
    t = build_timeline([point("c", "2026-01-03T00:00:00Z", "story-2"), point("a", "2026-01-01T00:00:00Z"), point("b", "2026-01-02T00:00:00Z")], [])
    assert [p["id"] for p in t["points"]] == ["a", "b", "c"] and [p["storyId"] for p in t["points"]] == ["story-1", "story-1", "story-2"]

    t = build_timeline([point("a", "2026-01-01T01:00:00Z"), point("b", "2026-01-01T20:00:00Z"), point("c", "2026-01-04T09:00:00Z")], [])
    assert t["granularity"] == "day"
    assert t["volume"] == [{"periodStart": d(f"2026-01-0{n}T00:00:00Z"), "count": c} for n, c in ((1, 2), (2, 0), (3, 0), (4, 1))]

    t = build_timeline([point("a", "2026-01-01T01:10:00Z"), point("b", "2026-01-01T03:40:00Z")], [])
    assert (t["granularity"], [v["count"] for v in t["volume"]]) == ("hour", [1, 0, 1])

    t = build_timeline([point("a", "2026-01-01T00:00:00Z"), point("b", "2026-06-01T00:00:00Z")], [])
    assert t["granularity"] == "week" and len(t["volume"]) <= 60 and t["volume"][-1]["count"] == 1

    t = build_timeline([point("a", "2026-01-01T00:00:00Z")], [{"kind": "analysis_completed", "id": "run-1", "at": d("2026-01-04T00:00:00Z"), "lens": "student_context"}])
    assert t["to"] == d("2026-01-04T00:00:00Z") and [v["count"] for v in t["volume"]] == [1, 0, 0, 0]

    events = [
        {"kind": "analysis_completed", "id": "run-1", "at": d("2026-01-04T00:00:00Z"), "lens": "student_context"},
        {"kind": "evidence_frozen", "id": "set-1", "at": d("2026-01-01T00:00:00Z"), "articleCount": 4},
    ]
    t = build_timeline([], events)
    assert (t["from"], t["to"], [e["id"] for e in t["events"]], t["volume"]) == (d("2026-01-01T00:00:00Z"), d("2026-01-04T00:00:00Z"), ["set-1", "run-1"], [])
    assert to_lanes(t) == [] and to_lanes(build_timeline([], [])) == []


def test_to_lanes_shares_the_axis_orders_by_first_coverage_and_skips_loose_articles():
    t = build_timeline([point("a", "2026-01-01T00:00:00Z"), point("b", "2026-01-02T00:00:00Z"), point("c", "2026-01-02T00:00:00Z", "story-2"), point("d", "2026-01-04T00:00:00Z", "story-2")], [])
    assert to_lanes(t) == [{"storyId": "story-1", "volume": [1, 1, 0, 0]}, {"storyId": "story-2", "volume": [0, 1, 0, 1]}]
    t = build_timeline([point("late", "2026-01-03T00:00:00Z", "story-late"), point("early", "2026-01-01T00:00:00Z", "story-early")], [])
    assert [lane["storyId"] for lane in to_lanes(t)] == ["story-early", "story-late"]
    t = build_timeline([point("a", "2026-01-01T00:00:00Z"), point("loose", "2026-01-02T00:00:00Z", None)], [])
    assert [lane["storyId"] for lane in to_lanes(t)] == ["story-1"]


def test_the_semantic_cutoff_is_the_search_semantic_max_distance_setting(world):
    # Mock vectors of unrelated text sit far beyond the default 0.6, so widening the cutoff to the whole range admits them.
    app = world.h.client.app
    narrow = ids(get(world.h, "/search", q=SEMANTIC_QUERY).json())
    app.state.settings = app.state.settings.model_copy(update={"search_semantic_max_distance": 2})
    wide = ids(get(world.h, "/search", q=SEMANTIC_QUERY).json())
    assert set(narrow) < set(wide)
