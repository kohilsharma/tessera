"""The Investor dashboard, watchlist, Story market panel and market read (S01-16, #135).

Ports of `backend/tests/{watchlist,marketPanel,marketReadRoute}.test.ts` and the Investor parts of `dashboard.test.ts`; expected
values are theirs. `parity/cases/market.toml` compared the same handlers with Express until 43ce581 on a restored copy of the corpus.
"""

import json

import pytest
from tessera.generation.comparable import COMPARABLE_STORIES_CACHE_KEY, invalidate_comparable_stories_cache
from tessera.lib.cache import Cache
from tessera.market.provider import MockMarketProvider
from tessera.synthesis import MockSynthesisProvider, SynthesisIdentity
from tests.test_auth import h  # noqa: F401
from tests.test_generation import DIMENSIONS, vector
from tests.test_readers import API, Corpus, get

MISSING = "00000000-0000-4000-8000-000000000000"


@pytest.fixture(autouse=True)
def high_limit(monkeypatch):
    """The 10/minute generation limit is its own test below; autouse, so it is set before `h` builds the app."""
    monkeypatch.setenv("GENERATION_RATE_LIMIT_MAX", "1000")


@pytest.fixture
def limit_two(high_limit, monkeypatch):
    monkeypatch.setenv("GENERATION_RATE_LIMIT_MAX", "2")


@pytest.fixture
def corpus(h):  # noqa: F811
    for sub, role in (("user_s", "student"), ("user_i", "investor"), ("user_a", "admin"), ("user_i2", "investor")):
        h.add_user(sub, role=role)
    return Corpus(h)


def request(h, method, path, sub="user_i", **kw):  # noqa: F811
    return h.client.request(method, API + path, headers=h.headers(sub) if sub else {}, **kw)


def member(c, story, publisher, title, status="auto_accepted", plane=None, mode="manual_fixture", published="2026-01-05T00:00:00.000Z"):
    article = c.article(publisher, story, status=status, mode=mode, title=title, text=f"{title} body text", published=published)
    if plane is not None:
        c.h.sql("UPDATE articles SET embedding = CAST(:v AS vector) WHERE id = :a", v=vector(plane, hash(title) % 512), a=article)
    return article


def organization(h, name, ticker, normalized=None):  # noqa: F811
    h.sql(
        "INSERT INTO entities (kind, \"canonicalName\", \"normalizedName\", ticker) VALUES ('organization', :n, :m, :t)",
        n=name, m=normalized or name.lower(), t=ticker,
    )


def annotate(h, article, surface, times=1):  # noqa: F811
    for offset in range(times):
        h.sql("INSERT INTO gkg_annotations (\"articleId\", kind, \"surfaceName\", \"charOffset\") VALUES (:a, 'organization', :s, :o)", a=article, s=surface, o=offset)


# --- access: 401 signed out, 403 for another role -----------------------------------------------------------------------------

ROUTES = [
    ("GET", "/dashboard/investor"), ("GET", "/watchlist"), ("POST", "/watchlist"), ("DELETE", f"/watchlist/{MISSING}"),
    ("POST", f"/stories/{MISSING}/market-read"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_investor_handler_is_401_signed_out_and_403_to_a_student_and_an_admin(h, corpus, method, path):  # noqa: F811
    assert request(h, method, path, sub=None).status_code == 401
    assert [request(h, method, path, sub=sub).status_code for sub in ("user_s", "user_a")] == [403, 403]
    assert request(h, method, path).status_code not in (401, 403)


# --- watchlist ----------------------------------------------------------------------------------------------------------------

def test_an_investor_creates_lists_and_removes_owned_tickers(h, corpus):  # noqa: F811
    created = request(h, "POST", "/watchlist", json={"kind": "ticker", "value": " aapl "})
    assert created.status_code == 201
    assert list(created.json()) == ["id", "kind", "value", "createdAt"]
    assert (created.json()["kind"], created.json()["value"]) == ("ticker", "AAPL") and created.json()["createdAt"].endswith("Z")
    listed = request(h, "GET", "/watchlist").json()
    assert listed == {"items": [created.json()]}
    removed = request(h, "DELETE", f"/watchlist/{created.json()['id']}")
    assert (removed.status_code, removed.content) == (204, b"")
    assert request(h, "GET", "/watchlist").json() == {"items": []}


def test_sectors_are_lowercased_duplicates_are_409_and_bad_input_is_422_in_the_house_shape(h, corpus):  # noqa: F811
    assert request(h, "POST", "/watchlist", json={"kind": "sector", "value": "Technology"}).json()["value"] == "technology"
    dup = request(h, "POST", "/watchlist", json={"kind": "sector", "value": "technology"})
    assert (dup.status_code, dup.json()) == (409, {"error": "That item is already on your watchlist"})
    for body, message in [
        ({"kind": "ticker", "value": "bad ticker"}, "value must be a valid Ticker"),
        ({"kind": "sector", "value": "cooking"}, "value must be a valid Story category"),
        ({"kind": "index", "value": "x"}, "kind must be sector or ticker"),
        ({"value": "AAPL"}, "kind must be sector or ticker"),
        ({"kind": "ticker", "value": "   "}, "value is required"),
        ({"kind": "ticker", "value": 5}, "value is required"),
        ({"kind": "ticker"}, "value is required"),
        ([], "kind must be sector or ticker"),
    ]:
        res = request(h, "POST", "/watchlist", json=body)
        assert (res.status_code, res.json()) == (422, {"error": message}), body
    assert request(h, "POST", "/watchlist").json() == {"error": "kind must be sector or ticker"}  # no body at all


def test_the_same_value_under_another_kind_or_another_owner_is_not_a_duplicate(h, corpus):  # noqa: F811
    assert request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "AAPL"}).status_code == 201
    assert request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "AAPL"}, sub="user_i2").status_code == 201
    assert request(h, "GET", "/watchlist").json()["items"][0]["value"] == "AAPL" and len(request(h, "GET", "/watchlist").json()["items"]) == 1


def test_another_investors_item_is_a_404_and_is_left_alone(h, corpus):  # noqa: F811
    mine = request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "NVDA"}).json()
    for item_id in (mine["id"], MISSING, "not-a-uuid", mine["id"].upper()[:-1]):
        res = request(h, "DELETE", f"/watchlist/{item_id}", sub="user_i2")
        assert (res.status_code, res.json()) == (404, {"error": "Watchlist item not found"}), item_id
    assert request(h, "GET", "/watchlist", sub="user_i2").json() == {"items": []}
    assert request(h, "GET", "/watchlist").json()["items"] == [mine]
    # an upper-case spelling of an id is the same id, and still the owner's
    assert request(h, "DELETE", f"/watchlist/{mine['id'].upper()}").status_code == 204


def test_the_list_is_oldest_first(h, corpus):  # noqa: F811
    for value in ("MSFT", "AAPL", "NVDA"):
        request(h, "POST", "/watchlist", json={"kind": "ticker", "value": value})
    assert [i["value"] for i in request(h, "GET", "/watchlist").json()["items"]] == ["MSFT", "AAPL", "NVDA"]


# --- Investor dashboard -------------------------------------------------------------------------------------------------------

def test_an_empty_corpus_gives_an_empty_dashboard_in_the_reference_key_order(h, corpus):  # noqa: F811
    body = request(h, "GET", "/dashboard/investor").json()
    assert body == {"role": "investor", "watchlistTotal": 0, "watchlist": [], "sectors": [], "comparableStories": []}
    assert list(body) == ["role", "watchlistTotal", "watchlist", "sectors", "comparableStories"]


def test_the_corpus_rolls_up_by_sector_over_accepted_members_only(h, corpus):  # noqa: F811
    p = corpus.publisher("sector-wire.example")
    tech = corpus.story("Chip capacity expands", category="technology")
    member(corpus, tech, p, "Fab announces new line")
    member(corpus, tech, p, "Held for review", status="pending_review")
    corpus.story("Quiet science story", category="science")
    body = request(h, "GET", "/dashboard/investor").json()
    assert body["sectors"] == [
        {"category": "science", "storyCount": 1, "articleCount": 0},
        {"category": "technology", "storyCount": 1, "articleCount": 1},
    ]


def test_each_watchlist_row_carries_the_counts_and_freshness_behind_it(h, corpus):  # noqa: F811
    guardian = corpus.publisher("watchlist-guardian.example", name="Guardian", leaning="left")
    plain = corpus.publisher("watchlist-plain.example", name="Plain")
    story = corpus.story("Apple ships", category="business", updated="2026-01-02T00:00:00.000Z")
    first = member(corpus, story, guardian, "Apple ships")
    second = member(corpus, story, plain, "Also Apple")
    member(corpus, story, guardian, "Additional Apple report 0")
    member(corpus, story, guardian, "Additional Apple report 1", status="pending_review")
    corpus.article(guardian, None, title="Additional Apple report 2")
    organization(h, "Apple", "AAPL")
    for article in (first, second):
        annotate(h, article, "Apple")
    evidence_set = h.sql('INSERT INTO evidence_sets ("storyId", "contentHash", "articleCount", "distinctPublisherCount") VALUES (:s, :h, 2, 2) RETURNING id', s=story, h="x")[0][0]
    h.sql(
        'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt") '
        "VALUES (:s, :e, 'investor_implication', 'v1', 'completed', 'mock', 'mock', now(), now())", s=story, e=evidence_set,
    )
    request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "AAPL"})
    request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "NOSTORY"})
    request(h, "POST", "/watchlist", json={"kind": "sector", "value": "business"})
    request(h, "POST", "/watchlist", json={"kind": "sector", "value": "health"})

    body = request(h, "GET", "/dashboard/investor").json()
    ticker, nostory, sector, empty_sector = body["watchlist"]
    assert body["watchlistTotal"] == 4
    assert list(ticker) == ["id", "kind", "value", "createdAt", "quote", "quoteStatus", "stats"]
    assert ticker["stats"] == {"storyCount": 1, "lastUpdatedAt": "2026-01-02T00:00:00.000Z"}
    assert (ticker["quoteStatus"], ticker["quote"]["ticker"], ticker["quote"]["source"]) == ("ready", "AAPL", "mock")
    assert nostory["stats"] == {"storyCount": 0, "lastUpdatedAt": None} and nostory["quoteStatus"] == "ready"
    assert list(sector) == ["id", "kind", "value", "createdAt", "coverage"]
    assert sector["coverage"] == {
        "storyCount": 1, "articleCount": 3, "analysedCount": 1,
        "coverageSpectrum": {"left": 2, "centre": 0, "right": 0, "unrated": 1, "total": 3, "blindspot": "left"},
    }
    assert empty_sector["coverage"] == {
        "storyCount": 0, "articleCount": 0, "analysedCount": 0,
        "coverageSpectrum": {"left": 0, "centre": 0, "right": 0, "unrated": 0, "total": 0, "blindspot": None},
    }


def test_a_mock_quote_keeps_its_label_in_the_json(h, corpus):  # noqa: F811
    """ADR-0036: a Mock price is never shown as though a market produced it."""
    request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "NVDA"})
    quote = request(h, "GET", "/dashboard/investor").json()["watchlist"][0]["quote"]
    assert list(quote) == ["ticker", "price", "change", "changePercent", "previousClose", "asOf", "source"]
    assert quote["source"] == "mock" and quote["asOf"] == "2026-01-01T00:00:00.000Z"


def test_the_dashboard_shows_the_first_50_and_states_the_total(h, corpus):  # noqa: F811
    for n in range(52):
        request(h, "POST", "/watchlist", json={"kind": "ticker", "value": f"T{n}"})
    body = request(h, "GET", "/dashboard/investor").json()
    assert (body["watchlistTotal"], len(body["watchlist"])) == (52, 50)


def test_an_unavailable_market_is_stated_per_row_and_the_rest_still_loads(h, corpus, monkeypatch):  # noqa: F811
    class Down:
        def quotes(self, tickers):
            raise RuntimeError("down")

    monkeypatch.setattr("tessera.market.service.create_market_provider", lambda _settings: Down())
    request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "AAPL"})
    row = request(h, "GET", "/dashboard/investor").json()["watchlist"][0]
    assert (row["quote"], row["quoteStatus"]) == (None, "unavailable")


def _comparable_world(h, corpus):  # noqa: F811
    one, two = corpus.publisher("comparable-one.example"), corpus.publisher("comparable-two.example")
    comparable = corpus.story("Interconnector timetable slips", category="technology", first="2026-01-02T00:00:00.000Z", updated="2026-01-10T00:00:00.000Z")
    member(corpus, comparable, one, "Timetable slips to 2029", plane=1)
    member(corpus, comparable, two, "Operator confirms new date", plane=2)
    older = corpus.story("Earlier comparable Story", updated="2026-01-03T00:00:00.000Z")
    member(corpus, older, one, "First filing on the older story", plane=3)
    member(corpus, older, two, "Second filing on the older story", plane=4)
    alone = corpus.story("Single outlet on the tariff review")
    member(corpus, alone, one, "Tariff review opens", plane=5)
    member(corpus, alone, one, "Tariff review continues", plane=6)
    proposed = corpus.story("Second outlet only proposed")
    member(corpus, proposed, one, "First word on the audit", plane=7)
    member(corpus, proposed, two, "Possibly the same audit", status="pending_review", plane=8)
    unembedded = corpus.story("Awaiting the next clustering run")
    member(corpus, unembedded, one, "Filed but unembedded")
    member(corpus, unembedded, two, "Also unembedded")
    wire = corpus.story("One wire report under two mastheads")
    for publisher, title in ((one, "Wire filing under the first masthead"), (two, "Wire filing under the second masthead")):
        article = corpus.article(publisher, wire, mode="manual_fixture", title=title, text=f"{title} body")
        h.sql("UPDATE articles SET embedding = CAST(:v AS vector) WHERE id = :a", v="[" + ",".join(["1"] + ["0"] * (DIMENSIONS - 1)) + "]", a=article)
    return comparable, older, alone, proposed, unembedded, wire


def test_it_registers_the_stories_an_investor_can_read_comparatively_and_only_those(h, corpus):  # noqa: F811
    comparable, older, *excluded = _comparable_world(h, corpus)
    listed = request(h, "GET", "/dashboard/investor").json()["comparableStories"]
    assert listed[0] == {
        "id": comparable, "title": "Interconnector timetable slips", "category": "technology", "publisherCount": 2,
        "lastSeenAt": "2026-01-02T00:00:00.000Z", "coverageSpectrum": {"left": 0, "centre": 0, "right": 0, "unrated": 2, "total": 2, "blindspot": None},
    }
    assert list(listed[0]) == ["id", "title", "category", "publisherCount", "lastSeenAt", "coverageSpectrum"]
    ids = [s["id"] for s in listed]
    # unrated both, two Publishers both: lastUpdatedAt decides, newest first
    assert ids == [comparable, older]
    assert not set(excluded) & set(ids)


def test_stories_are_ranked_by_coverage_balance_and_never_filtered_on_it(h, corpus):  # noqa: F811
    guardian = corpus.publisher("balance-guardian.example", leaning="left")
    fox = corpus.publisher("balance-fox.example", leaning="right")
    aljazeera = corpus.publisher("balance-aljazeera.example", leaning="left")
    plain, plain_two = corpus.publisher("balance-plain.example"), corpus.publisher("balance-plain-two.example")
    balanced = corpus.story("Balanced across the spectrum", updated="2026-01-01T00:00:00.000Z")
    for plane, (pub, title) in enumerate(((guardian, "Left filing"), (fox, "Right filing"), (guardian, "Second left"), (guardian, "Third left")), 1):
        member(corpus, balanced, pub, title, plane=plane)
    member(corpus, balanced, plain, "Pending does not add a Publisher", status="pending_review")
    single = corpus.story("Only the left covers this", updated="2026-01-09T00:00:00.000Z")
    member(corpus, single, guardian, "One left filing", plane=10)
    member(corpus, single, aljazeera, "Another left filing", plane=11)
    unrated = corpus.story("Nobody here is rated", updated="2026-01-10T00:00:00.000Z")
    member(corpus, unrated, plain, "Unrated filing one", plane=12)
    member(corpus, unrated, plain_two, "Unrated filing two", plane=13)
    listed = request(h, "GET", "/dashboard/investor").json()["comparableStories"]
    assert [s["id"] for s in listed] == [balanced, single, unrated]
    # counted over accepted Articles (D70), as the Story page counts them: three left filings and one right, not one Publisher each
    assert listed[0]["coverageSpectrum"] == {"left": 3, "centre": 0, "right": 1, "unrated": 0, "total": 4, "blindspot": None}
    assert listed[1]["coverageSpectrum"]["left"] == 2 and listed[2]["coverageSpectrum"]["unrated"] == 2


def test_a_row_shows_the_story_pages_spectrum_over_articles_while_ranking_stays_on_publishers(h, corpus):  # noqa: F811
    left = corpus.publisher("spectrum-left.example", leaning="left")
    right = corpus.publisher("spectrum-right.example", leaning="right")
    plain, plain_two = corpus.publisher("spectrum-plain.example"), corpus.publisher("spectrum-plain-two.example")
    # 2 Publishers, 5 Articles: one outlet files four of them, one of the four is not embedded so ranking cannot see it
    heavy = corpus.story("One outlet files most of it", updated="2026-01-01T00:00:00.000Z")
    for plane, title in enumerate(("Left one", "Left two", "Left three"), 1):
        member(corpus, heavy, left, title, plane=plane)
    member(corpus, heavy, left, "Left unembedded")
    member(corpus, heavy, right, "Right one", plane=4)
    # ranking is per eligible Publisher: two rated sides beat the newer Story with none, whatever the Article counts say
    other = corpus.story("Two unrated outlets", updated="2026-01-09T00:00:00.000Z")
    member(corpus, other, plain, "Unrated one", plane=5)
    member(corpus, other, plain_two, "Unrated two", plane=6)
    listed = request(h, "GET", "/dashboard/investor").json()["comparableStories"]
    assert [s["id"] for s in listed] == [heavy, other]
    assert listed[0]["publisherCount"] == 2
    assert listed[0]["coverageSpectrum"] == {"left": 4, "centre": 0, "right": 1, "unrated": 0, "total": 5, "blindspot": "left"}
    for row in listed:
        assert row["coverageSpectrum"] == request(h, "GET", f"/stories/{row['id']}").json()["coverageSpectrum"]


def test_a_register_cached_under_the_old_key_is_not_served(h, corpus):  # noqa: F811
    assert COMPARABLE_STORIES_CACHE_KEY == "comparable-stories:v3"
    one, two = corpus.publisher("stale-one.example"), corpus.publisher("stale-two.example")
    story = corpus.story("Fresh story")
    member(corpus, story, one, "Stale one", plane=1)
    member(corpus, story, two, "Stale two", plane=2)
    stale = {"id": "x", "title": "t", "category": "science", "publisherCount": 2, "lastSeenAt": "2026-01-01T00:00:00.000Z",
             "coverageSpectrum": {"left": 0, "centre": 0, "right": 0, "unrated": 2, "total": 2, "blindspot": None}}
    h.client.app.state.cache.set("comparable-stories:v2", [stale], 60)
    assert [s["id"] for s in request(h, "GET", "/dashboard/investor").json()["comparableStories"]] == [story]


def test_a_membership_writer_invalidates_the_current_key(h, corpus):  # noqa: F811
    cache = h.client.app.state.cache
    cache.set(COMPARABLE_STORIES_CACHE_KEY, [], 60)
    invalidate_comparable_stories_cache(cache)
    assert cache.get(COMPARABLE_STORIES_CACHE_KEY) is None


def test_the_register_is_capped_at_ten_and_cached_briefly(h, corpus):  # noqa: F811
    one, two = corpus.publisher("cap-one.example"), corpus.publisher("cap-two.example")
    for n in range(12):
        story = corpus.story(f"Capped story {n:02}", updated=f"2026-01-{n + 1:02}T00:00:00.000Z")
        member(corpus, story, one, f"Cap one {n}", plane=n)
        member(corpus, story, two, f"Cap two {n}", plane=n + 20)
    first = request(h, "GET", "/dashboard/investor").json()["comparableStories"]
    assert len(first) == 10 and first[0]["title"] == "Capped story 11"
    # served from the cache for its 30 seconds, as the reference does: a Story removed meanwhile is still listed
    h.sql("DELETE FROM stories WHERE title = 'Capped story 11'")
    assert request(h, "GET", "/dashboard/investor").json()["comparableStories"] == first
    h.client.app.state.cache.delete(COMPARABLE_STORIES_CACHE_KEY)
    assert request(h, "GET", "/dashboard/investor").json()["comparableStories"][0]["title"] == "Capped story 10"


def test_a_cached_register_of_the_wrong_shape_is_a_miss(h, corpus):  # noqa: F811
    cache = h.client.app.state.cache
    for bad in ([{"id": "x"}], {"not": "a list"}, [{"id": "x", "title": "t", "category": "cooking", "publisherCount": 2, "lastSeenAt": "2026-01-01T00:00:00.000Z",
                                                        "coverageSpectrum": {"left": 0, "centre": 0, "right": 0, "unrated": 0, "total": 0, "blindspot": None}}]):
        cache.set(COMPARABLE_STORIES_CACHE_KEY, bad, 60)
        assert request(h, "GET", "/dashboard/investor").json()["comparableStories"] == []
    no_key = {"id": "x", "title": "t", "category": "science", "publisherCount": 2, "lastSeenAt": "2026-01-01T00:00:00.000Z",
              "coverageSpectrum": {"left": 0, "centre": 0, "right": 0, "unrated": 2, "total": 2}}
    cache.set(COMPARABLE_STORIES_CACHE_KEY, [no_key], 60)  # `blindspot` absent is not `null`: a miss
    assert request(h, "GET", "/dashboard/investor").json()["comparableStories"] == []
    good = {"id": "x", "title": "t", "category": "science", "publisherCount": 2, "lastSeenAt": "2026-01-01",
            "coverageSpectrum": {"left": 0, "centre": 0, "right": 0, "unrated": 2, "total": 2, "blindspot": None}}
    cache.set(COMPARABLE_STORIES_CACHE_KEY, [good], 60)
    assert request(h, "GET", "/dashboard/investor").json()["comparableStories"] == [{**good, "lastSeenAt": "2026-01-01T00:00:00.000Z"}]


# --- Story market panel (GET /stories/:id for an Investor) --------------------------------------------------------------------

def nvidia_story(h, corpus, ticker="NVDA"):  # noqa: F811
    p = corpus.publisher("market.example", name="Market Wire")
    story = corpus.story("Market story", category="technology")
    article = corpus.article(p, story, mode="metadata_only", text=None, title="Market report")
    organization(h, "NVIDIA Corporation", ticker, "nvidia corporation")
    annotate(h, article, "NVIDIA Corporation")
    return story


def test_an_investor_gets_a_quoted_series_and_indicators(h, corpus):  # noqa: F811
    story = nvidia_story(h, corpus)
    body = request(h, "GET", f"/stories/{story}").json()
    assert (body["marketStatus"], body["marketTotal"], len(body["market"])) == ("ready", 1, 1)
    panel = body["market"][0]
    assert list(panel) == ["entity", "quote", "indicators", "series"]
    assert list(panel["entity"]) == ["id", "canonicalName", "ticker"] and panel["entity"]["ticker"] == "NVDA"
    assert panel["quote"]["source"] == "mock" and panel["quote"]["ticker"] == "NVDA"
    assert all(isinstance(panel["indicators"][k], float) for k in ("sma50", "rsi14", "volatility"))
    assert len(panel["series"]) >= 252 and list(panel["series"][0]) == ["date", "close", "adjClose"]
    # the market fields sit after `articles` and before any role panel
    assert list(body)[-4:] == ["articles", "market", "marketStatus", "marketTotal"]


def test_no_other_role_gets_the_investor_panel(h, corpus):  # noqa: F811
    story = nvidia_story(h, corpus)
    for sub in ("user_s", "user_a"):
        body = get(h, f"/stories/{story}", sub=sub).json()
        assert not {"market", "marketStatus", "marketTotal"} & set(body)


def test_a_story_with_no_ticker_is_an_honest_empty_market(h, corpus):  # noqa: F811
    story = nvidia_story(h, corpus, ticker=None)
    body = request(h, "GET", f"/stories/{story}").json()
    assert (body["market"], body["marketStatus"], body["marketTotal"]) == (None, "empty", 0)


def test_a_provider_outage_is_unavailable_not_empty(h, corpus, monkeypatch):  # noqa: F811
    story = nvidia_story(h, corpus)

    class Down:
        def quotes(self, tickers):
            raise RuntimeError("down")

        def daily_series(self, ticker):
            raise RuntimeError("down")

    monkeypatch.setattr("tessera.market.service.create_market_provider", lambda _settings: Down())
    body = request(h, "GET", f"/stories/{story}").json()
    assert (body["market"], body["marketStatus"], body["marketTotal"]) == (None, "unavailable", 1)


def test_a_pending_only_mention_does_not_resolve_a_ticker(h, corpus):  # noqa: F811
    p = corpus.publisher("pending-market.example")
    story = corpus.story("Pending mention")
    article = corpus.article(p, story, status="pending_review", title="Apple unveils")
    organization(h, "Apple", "AAPL")
    annotate(h, article, "Apple")
    assert request(h, "GET", f"/stories/{story}").json()["marketStatus"] == "empty"


def test_a_title_naming_an_organization_outranks_one_merely_mentioned_more_often(h, corpus):  # noqa: F811
    p = corpus.publisher("ranking.example")
    story = corpus.story("Apple story", category="technology")
    article = corpus.article(p, story, mode="metadata_only", title="Apple unveils its next in-house chip", text=None)
    organization(h, "Apple", "AAPL")
    organization(h, "Google", "GOOGL")
    annotate(h, article, "Apple")
    annotate(h, article, "Google", 3)
    body = request(h, "GET", f"/stories/{story}").json()
    assert body["marketTotal"] == 2
    assert [panel["entity"]["ticker"] for panel in body["market"]] == ["AAPL", "GOOGL"]


def test_a_title_tie_breaks_on_mentions_and_then_alphabetically(h, corpus):  # noqa: F811
    p = corpus.publisher("ranking.example")
    story = corpus.story("Chip race", category="technology")
    article = corpus.article(p, story, mode="metadata_only", title="Nvidia and Apple both raise prices", text=None)
    for name, ticker in (("Nvidia", "NVDA"), ("Apple", "AAPL"), ("Boeing", "BA")):
        organization(h, name, ticker)
    annotate(h, article, "Nvidia", 2)
    annotate(h, article, "Apple", 1)
    annotate(h, article, "Boeing", 5)
    assert [p["entity"]["ticker"] for p in request(h, "GET", f"/stories/{story}").json()["market"]] == ["NVDA", "AAPL", "BA"]


def test_an_alias_folds_a_surface_name_into_its_survivor(h, corpus):  # noqa: F811
    p = corpus.publisher("alias.example")
    story = corpus.story("Alias story")
    article = corpus.article(p, story, mode="metadata_only", title="Alphabet Inc results", text=None)
    organization(h, "Alphabet", "GOOGL")
    h.sql("INSERT INTO entity_aliases (kind, \"normalizedName\", \"targetNormalizedName\") VALUES ('organization', 'google', 'alphabet')")
    annotate(h, article, "Google")
    assert [p["entity"]["ticker"] for p in request(h, "GET", f"/stories/{story}").json()["market"]] == ["GOOGL"]


def companies(h, corpus, *titles, annotated=()):  # noqa: F811
    """The companies an Investor sees on a Story whose Articles carry these headlines, with GDELT naming `annotated` on the first."""
    p = corpus.publisher("headline.example")
    story = corpus.story("Headline story")
    articles = [corpus.article(p, story, mode="metadata_only", title=title, text=None) for title in titles]
    for surface, times in annotated:
        annotate(h, articles[0], surface, times)
    body = request(h, "GET", f"/stories/{story}").json()
    panels = body["market"] or []
    assert body["marketTotal"] == len(panels) == len({panel["entity"]["id"] for panel in panels})
    return [(panel["entity"]["canonicalName"], panel["entity"]["ticker"]) for panel in panels]


def test_a_headline_resolves_a_ticker_on_every_surface_with_no_annotation_and_no_entity(h, corpus):  # noqa: F811
    assert companies(h, corpus, "Regulator opens a probe", "WSJ: SEC opens probe into Nvidia’s disclosures") == [("Nvidia", "NVDA")]
    request(h, "POST", "/watchlist", json={"kind": "ticker", "value": "NVDA"})
    assert request(h, "GET", "/dashboard/investor").json()["watchlist"][0]["stats"]["storyCount"] == 1
    assert get(h, "/search", ticker="NVDA").json()["total"] == 2


def test_a_headline_company_keeps_the_headlines_own_name(h, corpus):  # noqa: F811
    organization(h, "Facebook", "META")
    assert companies(h, corpus, "Meta sues a regulator") == [("Meta", "META")]


@pytest.mark.parametrize("title", [
    "US intel points to a new site", "Report: U.S. Intel Indicates a Plot", "Chief Faces Classified House Intel Hearing", "Intelligence chief resigns",
    "Hunting for hidden fires in the Amazon", "Isolated Amazon tribe emerges", "Pineapple and metal prices rise",
])
def test_an_ordinary_word_or_place_in_a_headline_is_not_a_company(h, corpus, title):  # noqa: F811
    assert companies(h, corpus, title) == []


def test_a_company_still_counts_beside_the_ordinary_word(h, corpus):  # noqa: F811
    assert companies(h, corpus, "Intel sues over leaked US intel") == [("Intel", "INTC")]


def test_a_headline_never_repeats_a_ticker_and_its_annotated_entity_takes_the_place(h, corpus):  # noqa: F811
    for name, ticker in (("Walt Disney", "DIS"), ("Nvidia", "NVDA")):
        organization(h, name, ticker)
    titles = ["Disney sues Google and YouTube"]
    assert companies(h, corpus, *titles, annotated=[("Walt Disney", 1), ("Nvidia", 4)]) == [("Walt Disney", "DIS"), ("Google", "GOOGL"), ("Nvidia", "NVDA")]


def test_a_headline_lifts_only_the_organization_it_names(h, corpus):  # noqa: F811
    for name, ticker in (("Google", "GOOGL"), ("YouTube", "GOOGL"), ("Nvidia", "NVDA")):
        organization(h, name, ticker)
    ranked = companies(h, corpus, "Google and Nvidia sign a deal", annotated=[("YouTube", 5), ("Nvidia", 2), ("Google", 1)])
    assert [name for name, _ in ranked] == ["Nvidia", "Google", "YouTube"]


def test_a_headline_company_ranks_above_one_the_annotations_only_mention(h, corpus):  # noqa: F811
    organization(h, "Nvidia", "NVDA")
    assert companies(h, corpus, "Tesla and SpaceX end merger talks", annotated=[("Nvidia", 4)]) == [("Tesla", "TSLA"), ("Nvidia", "NVDA")]


# --- market read ----------------------------------------------------------------------------------------------------------------

class Spy(MockSynthesisProvider):
    def __init__(self, answer=None) -> None:
        self.prompts, self.answer = [], answer

    def complete(self, request):
        self.prompts.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if self.answer is not None else super().complete(request)


class MarketPriced(MockMarketProvider):
    """The Mock's figures under a market's name, with no network: no Read is written over quotes sourced "mock"."""

    def quotes(self, tickers):
        return [{**quote, "source": "tiingo"} for quote in super().quotes(tickers)]


class MarketWorld:
    def __init__(self, h, corpus) -> None:  # noqa: F811
        self.h, self.corpus = h, corpus
        self.story = corpus.story("Market story", category="technology", first="2026-01-01T00:00:00.000Z", updated="2026-01-06T00:00:00.000Z")
        self.articles = []
        for index, name in enumerate(("Northwind Ledger", "Harbour Dispatch")):
            publisher = corpus.publisher(f"market-{index}.example", name=name)
            self.articles.append(corpus.article(
                publisher, self.story, mode="feed_excerpt", published=f"2026-01-0{index + 4}T00:00:00.000Z",
                title="Northwind licence change reported" if index == 0 else "Approval remains pending",
                text="The company changed its licence terms." if index == 0 else "Officials said the approval remains pending.",
            ))
        organization(h, "Northwind", "NWD")
        annotate(h, self.articles[0], "Northwind")
        self.spy = Spy()
        self.use(self.spy)

    def use(self, provider, name="mock", model="mock"):
        self.h.client.app.state.synthesis = (provider, SynthesisIdentity(name, model))

    def post(self, story=None, sub="user_i"):
        return request(self.h, "POST", f"/stories/{story or self.story}/market-read", sub=sub)

    def quote(self, **fields):
        self.h.client.app.state.cache.set("quote:v1:mock:NWD", {"quote": {"ticker": "NWD", "source": "tiingo", **fields}}, 60)

    def cache_keys(self):
        client = self.h.client.app.state.cache.client
        return [k.decode() for k in client.scan_iter("tessera-server:market-read:v2:*")]

    def counts(self):
        return self.h.sql("SELECT (SELECT COUNT(*) FROM evidence_sets), (SELECT COUNT(*) FROM evidence_set_articles)")[0]


@pytest.fixture
def world(h, corpus, monkeypatch):  # noqa: F811
    monkeypatch.setattr("tessera.market.service.create_market_provider", lambda _settings: MarketPriced())
    return MarketWorld(h, corpus)


def test_no_market_read_is_written_over_simulated_prices_and_nothing_is_frozen_or_asked(world, monkeypatch):
    monkeypatch.setattr("tessera.market.service.create_market_provider", lambda _settings: MockMarketProvider())
    res = world.post()
    assert (res.status_code, res.json()) == (422, {"error": "Market reads are off while prices are simulated"})
    assert world.spy.prompts == [] and tuple(world.counts()) == (0, 0) and world.cache_keys() == []


def test_a_market_read_is_a_cited_frozen_answer_in_the_reference_shape(world):
    first = world.post()
    assert first.status_code == 200
    read = first.json()["marketRead"]
    # the reference spreads the whole validation, so `ok: true` rides along
    assert list(read) == ["ok", "read", "citations", "contentHash", "provider", "model", "generatedAt", "evidenceSetId", "citationDetails"]
    assert read["ok"] is True and read["citations"] == ["A1", "A2"] and (read["provider"], read["model"]) == ("mock", "mock")
    assert [list(d) for d in read["citationDetails"]] == [["evidenceId", "articleId", "title", "publisherName", "publishedAt"]] * 2
    assert [d["articleId"] for d in read["citationDetails"]] == world.articles
    assert read["citationDetails"][0]["publishedAt"] == "2026-01-04T00:00:00.000Z"
    rows = world.h.sql('SELECT "evidenceId", "articleId", "selectionReason" FROM evidence_set_articles WHERE "evidenceSetId" = :e ORDER BY "sourceRank"', e=read["evidenceSetId"])
    assert [(r[0], str(r[1]), r[2]) for r in rows] == [("A1", world.articles[0], "centroid_rank"), ("A2", world.articles[1], "centroid_rank")]
    assert "price" in world.spy.prompts[0].prompt and world.spy.prompts[0].task == "market_read" and world.spy.prompts[0].json is True


def test_a_cache_hit_reuses_the_original_frozen_evidence_and_writes_nothing(world):
    first, second = world.post(), world.post()
    assert (first.status_code, second.status_code) == (200, 200) and second.json() == first.json()
    assert len(world.spy.prompts) == 1
    assert tuple(world.counts()) == (1, 2)
    assert world.h.client.get(API + f"/stories/{world.story}/timeline", headers=world.h.headers("user_i")).json()["events"] is not None


def test_cached_answers_with_no_frozen_identity_or_malformed_citations_are_a_miss(world):
    first = world.post().json()["marketRead"]
    cache, key = world.h.client.app.state.cache, world.cache_keys()[0].removeprefix("tessera-server:")
    cache.set(key, {**first, "evidenceSetId": None}, 60)
    second = world.post().json()["marketRead"]
    assert second["evidenceSetId"] != first["evidenceSetId"]
    cache.set(key, {**second, "citations": ["A99"]}, 60)
    third = world.post().json()["marketRead"]
    assert third["citations"] == ["A1", "A2"] and third["evidenceSetId"] != second["evidenceSetId"]
    cache.set(key, {**third, "citationDetails": [{"evidenceId": "A1"}]}, 60)
    fourth = world.post().json()["marketRead"]
    assert len(fourth["citationDetails"]) == 2 and fourth["evidenceSetId"] != third["evidenceSetId"]
    for broken in ({**fourth, "generatedAt": "never"}, {**fourth, "provider": 5}, {**fourth, "citationDetails": [None, None]}, "x", [], {**fourth, "ok": None, "read": ""}):
        cache.set(key, broken, 60)
        res = world.post()
        assert res.status_code == 200, (broken, res.text)
        assert res.json()["marketRead"]["evidenceSetId"] != fourth["evidenceSetId"]
        fourth = world.post().json()["marketRead"]


def test_small_price_moves_reuse_the_read_and_bucket_crossings_reporting_and_identity_regenerate_it(world):
    world.use(Spy(json.dumps({"read": "Reporting describes a licence change while the indicators show the market data.", "citations": ["A1", "A2"]})))
    spy = world.h.client.app.state.synthesis[0]
    world.quote(price=104.4, change=1.2, changePercent=1.16)
    first = world.post().json()
    world.quote(price=104.51, change=1.31, changePercent=1.17)
    assert world.post().json() == first
    world.quote(price=106.1, change=2.9, changePercent=1.6)
    crossed = world.post()
    assert crossed.json()["marketRead"]["evidenceSetId"] != first["marketRead"]["evidenceSetId"]
    assert len(spy.prompts) == 2 and "price 104.40" in spy.prompts[0].prompt and "price 106.10" in spy.prompts[1].prompt
    world.h.sql("UPDATE articles SET \"analysisText\" = :t WHERE id = :a", t="A" * 950 + "first ending", a=world.articles[0])
    enriched = world.post().json()["marketRead"]
    world.h.sql("UPDATE articles SET \"analysisText\" = :t WHERE id = :a", t="A" * 950 + "second ending", a=world.articles[0])
    changed = world.post().json()["marketRead"]
    assert changed["evidenceSetId"] != enriched["evidenceSetId"]
    world.use(spy, "https://synthesis.example", "model-one")
    other_provider = world.post().json()["marketRead"]
    assert (other_provider["provider"], other_provider["model"]) == ("https://synthesis.example", "model-one")
    assert other_provider["contentHash"] != changed["contentHash"]
    world.use(spy, "https://synthesis.example", "model-two")
    assert world.post().json()["marketRead"]["contentHash"] != other_provider["contentHash"]


@pytest.mark.parametrize(("answer", "code"), [
    ("I cannot answer that.", "unparseable_output"),
    (json.dumps({"read": "Consider accumulating NWD.", "citations": ["A1"]}), "prohibited_investor_language"),
    (json.dumps({"read": "The licence change caused the price increase.", "citations": ["A1"]}), "prohibited_investor_language"),
    (json.dumps({"read": "x", "citations": []}), "claim_without_citation"),
    (json.dumps({"read": "x", "citations": ["A9"]}), "unknown_evidence_id"),
    (json.dumps({"citations": ["A1"]}), "schema_violation"),
])
def test_a_refusal_is_a_422_with_its_rule_and_is_never_cached(world, answer, code):
    world.use(Spy(answer))
    for _ in range(2):
        res = world.post()
        assert (res.status_code, res.json()) == (422, {"error": "This market read was refused before it could be shown", "errorCode": code})
        assert world.cache_keys() == []
    assert len(world.h.client.app.state.synthesis[0].prompts) == 2


def test_a_provider_failure_is_a_sanitized_500_and_a_later_request_recovers(world):
    world.use(Spy(RuntimeError("synthesis unavailable")))
    res = world.post()
    assert res.status_code == 500 and "synthesis unavailable" not in res.text
    world.use(Spy())
    assert world.post().status_code == 200


def test_a_cache_outage_is_fine_and_a_snapshot_failure_stops_before_the_model_is_asked(world):
    class Down:
        def get(self, key):
            raise ConnectionError

        def set(self, key, value, ex=None):
            raise ConnectionError

    world.h.client.app.state.cache = Cache(Down())
    assert world.post().status_code == 200
    world.h.sql('ALTER TABLE evidence_sets ADD CONSTRAINT reject_test_snapshot CHECK (false) NOT VALID')
    before = len(world.spy.prompts)
    assert world.post().status_code == 500
    assert len(world.spy.prompts) == before


def test_eight_accepted_articles_are_selected_chronologically_with_stable_ids_for_tied_dates(world):
    tied = "2026-01-04T00:00:00.000Z"
    world.h.sql("UPDATE articles SET \"publishedAt\" = :t WHERE id = :a", t=tied, a=world.articles[1])
    first_publisher = world.h.sql('SELECT "publisherId" FROM articles WHERE id = :a', a=world.articles[0])[0][0]
    articles = list(world.articles)
    for i in range(8):
        articles.append(world.corpus.article(first_publisher, world.story, mode="feed_excerpt", published=tied, title=f"Extra report {i}", text=f"Extra reporting {i}"))
    world.corpus.article(first_publisher, world.story, status="pending_review", published="2020-01-01T00:00:00.000Z", title="Pending report must not be cited")
    res = world.post()
    assert res.status_code == 200
    rows = world.h.sql('SELECT "evidenceId", "articleId" FROM evidence_set_articles WHERE "evidenceSetId" = :e ORDER BY "sourceRank"', e=res.json()["marketRead"]["evidenceSetId"])
    assert [r[0] for r in rows] == [f"A{n}" for n in range(1, 9)]
    assert [str(r[1]) for r in rows] == sorted(articles)[:8]


def test_a_missing_story_missing_market_data_and_missing_reporting_are_refused_without_a_freeze(world):
    for bad in ("not-a-uuid", MISSING):
        res = world.post(bad)
        assert (res.status_code, res.json()) == (404, {"error": "Story not found"})
    # an upper-case spelling is the same Story
    assert world.post(world.story.upper()).status_code == 200
    world.h.sql("DELETE FROM evidence_sets")
    world.h.client.app.state.cache.client.flushdb()
    world.h.sql("DELETE FROM entities WHERE ticker = 'NWD'")
    res = world.post()
    assert (res.status_code, res.json()) == (422, {"error": "This Story has no usable market data to read"})
    organization(world.h, "Northwind", "NWD")
    world.h.sql("UPDATE articles SET \"storyAssignmentStatus\" = 'pending_review'")
    # The market join is through accepted membership too, so a Story with no accepted reporting has no market data first: the
    # "no accepted reporting" refusal is only reachable between the two reads, as in the reference.
    res = world.post()
    assert (res.status_code, res.json()) == (422, {"error": "This Story has no usable market data to read"})
    assert tuple(world.counts()) == (0, 0)


def test_a_misconfigured_synthesis_host_does_not_hide_the_no_market_answer(world):
    """The reference reads the provider identity only after the two "unavailable" answers."""
    world.h.sql("UPDATE entities SET ticker = NULL WHERE ticker = 'NWD'")
    state = world.h.client.app.state
    state.synthesis, state.settings.synthesis_provider = None, "openai"
    assert world.post().json() == {"error": "This Story has no usable market data to read"}
    world.h.sql("UPDATE entities SET ticker = 'NWD' WHERE \"canonicalName\" = 'Northwind'")
    assert world.post().status_code == 500  # with market data the same setting is a sanitized 500


def test_the_market_read_has_the_generation_rate_limit(limit_two, h, corpus):  # noqa: F811
    statuses = [request(h, "POST", f"/stories/{MISSING}/market-read").status_code for _ in range(3)]
    assert statuses == [404, 404, 429]
