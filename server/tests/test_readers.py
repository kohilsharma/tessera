"""Stories, Articles and Publishers read through accepted membership (S01-09, #128).

Expected values are the reference's (`backend/src/routes/{stories,articles,publishers}.ts`, `lib/listQuery.ts`),
checked cross-stack until 43ce581 by `parity/cases/readers.toml`.
"""

import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from starlette.datastructures import QueryParams

from tessera.lib.coverage_spectrum import build_coverage_spectrum
from tessera.lib.list_query import parse_date
from tessera.lib.publisher_leaning import to_public_leaning
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)

API = "/api/v1"


class Corpus:
    def __init__(self, h) -> None:  # noqa: F811
        self.h = h

    def publisher(self, domain, name=None, terms="licensed", leaning=None, source="allsides") -> str:
        return str(self.h.sql(
            'INSERT INTO publishers (name, domain, "termsClass", leaning, "leaningSource") VALUES (:n, :d, :t, :l, :s) RETURNING id',
            n=name or domain, d=domain, t=terms, l=leaning, s=source if leaning else None,
        )[0][0])

    def story(self, title, category="world", first="2026-01-02T00:00:00.000Z", updated="2026-01-10T00:00:00.000Z", run=None) -> str:
        return str(self.h.sql(
            'INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt", "lastUpdatedAt", "clusteringRunId") '
            "VALUES (:s, :t, :c, :f, :f, :u, :r) RETURNING id",
            s=f"{title.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}", t=title, c=category, f=first, u=updated, r=run,
        )[0][0])

    def article(self, publisher, story=None, status="auto_accepted", mode="licensed_full_text", text="body", published="2026-01-03T00:00:00.000Z", title=None) -> str:
        return str(self.h.sql(
            'INSERT INTO articles ("publisherId", "storyId", "storyAssignmentStatus", "analysisTextMode", "analysisText", "publishedAt", title, url) '
            "VALUES (:p, :s, :st, :m, :x, :d, :t, :u) RETURNING id",
            p=publisher, s=story, st=status if story else None, m=mode, x=text, d=published,
            t=title or f"Article {uuid.uuid4().hex[:6]}", u=f"https://example.com/{uuid.uuid4().hex}",
        )[0][0])


@pytest.fixture
def corpus(h):  # noqa: F811
    for sub, role in (("user_s", "student"), ("user_i", "investor"), ("user_a", "admin")):
        h.add_user(sub, role=role)
    return Corpus(h)


def get(h, path, sub="user_s", **params):  # noqa: F811
    return h.client.get(API + path, params=params, headers=h.headers(sub) if sub else {})


# --- access -----------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/stories", "/stories/{id}", "/articles", "/articles/{id}", "/publishers"])
def test_every_handler_is_401_signed_out_and_open_to_each_role(h, corpus, path):  # noqa: F811
    p = corpus.publisher("a.example")
    s = corpus.story("One")
    a = corpus.article(p, s)
    path = path.format(id=s if "stories" in path else a)
    assert get(h, path, sub=None).status_code == 401
    assert [get(h, path, sub=sub).status_code for sub in ("user_s", "user_i", "user_a")] == [200, 200, 200]


def test_a_pending_assignment_appears_in_none_of_these_reads(h, corpus):  # noqa: F811
    p = corpus.publisher("pending.example", name="Pending Wire", leaning="left")
    story = corpus.story("Proposed only")
    article = corpus.article(p, story, status="pending_review", title="Held for review")
    for sub in ("user_s", "user_i", "user_a"):
        stories = get(h, "/stories", sub=sub).json()
        assert stories["items"][0]["articleCount"] == 0 and stories["items"][0]["coverageSpectrum"]["total"] == 0
        assert get(h, f"/stories/{story}", sub=sub).json()["articles"] == []
        assert get(h, "/articles", sub=sub).json()["items"] == []
        assert get(h, f"/articles/{article}", sub=sub).status_code == 404
        assert get(h, "/publishers", sub=sub, q="Pending").json()["items"] == []
    # nor through the filters that look at members
    assert get(h, "/stories", leaning="left").json()["items"] == []
    assert get(h, "/stories", publisher=p).json()["items"] == []
    assert get(h, "/articles", publisher=p).json()["total"] == 0


# --- list contract ----------------------------------------------------------------------------

def test_list_has_the_reference_envelope_and_story_fields(h, corpus):  # noqa: F811
    p = corpus.publisher("a.example", leaning="left")
    s = corpus.story("One")
    corpus.article(p, s)
    body = get(h, "/stories").json()
    assert list(body) == ["items", "page", "pageSize", "total", "totalPages"]
    assert (body["page"], body["pageSize"], body["total"], body["totalPages"]) == (1, 20, 1, 1)
    assert list(body["items"][0]) == [
        "id", "slug", "title", "summary", "category", "firstSeenAt", "lastSeenAt", "lastUpdatedAt", "articleCount", "coverageSpectrum",
    ]
    assert body["items"][0]["firstSeenAt"] == "2026-01-02T00:00:00.000Z"
    assert body["items"][0]["coverageSpectrum"] == {"left": 1, "centre": 0, "right": 0, "unrated": 0, "total": 1, "blindspot": None}


def test_stories_sort_by_last_updated_by_default_and_by_each_allowed_field(h, corpus):  # noqa: F811
    corpus.story("Bravo", first="2026-01-01T00:00:00.000Z", updated="2026-01-05T00:00:00.000Z")
    corpus.story("Alpha", first="2026-01-03T00:00:00.000Z", updated="2026-01-04T00:00:00.000Z")
    corpus.story("Charlie", first="2026-01-02T00:00:00.000Z", updated="2026-01-06T00:00:00.000Z")
    titles = lambda **q: [i["title"] for i in get(h, "/stories", **q).json()["items"]]  # noqa: E731
    assert titles() == ["Charlie", "Bravo", "Alpha"]
    assert titles(sort="lastUpdatedAt:asc") == ["Alpha", "Bravo", "Charlie"]
    assert titles(sort="firstSeenAt") == ["Alpha", "Charlie", "Bravo"]
    assert titles(sort="firstSeenAt:asc") == ["Bravo", "Charlie", "Alpha"]
    assert titles(sort="title:asc") == ["Alpha", "Bravo", "Charlie"]
    assert titles(sort="title:desc") == ["Charlie", "Bravo", "Alpha"]


def test_a_tie_on_the_sort_column_breaks_on_id_so_pages_never_repeat_a_row(h, corpus):  # noqa: F811
    ids = sorted(corpus.story(f"Tied {n}") for n in range(5))
    seen = [i["id"] for page in (1, 2, 3) for i in get(h, "/stories", pageSize=2, page=page, sort="title:asc").json()["items"]]
    assert sorted(seen) == ids and len(set(seen)) == 5


def test_paging_edges(h, corpus):  # noqa: F811
    for n in range(5):
        corpus.story(f"S{n}")
    last = get(h, "/stories", page=3, pageSize=2).json()
    assert (last["page"], last["total"], last["totalPages"], len(last["items"])) == (3, 5, 3, 1)
    past = get(h, "/stories", page=99, pageSize=2).json()
    assert (past["items"], past["page"], past["total"], past["totalPages"]) == ([], 99, 5, 3)
    empty = get(h, "/stories", category="sports").json()
    assert (empty["items"], empty["total"], empty["totalPages"]) == ([], 0, 1)


def test_story_filters(h, corpus):  # noqa: F811
    left, right = corpus.publisher("l.example", leaning="lean_left"), corpus.publisher("r.example", leaning="right")
    unrated = corpus.publisher("u.example")
    run = str(h.sql("INSERT INTO clustering_runs (status, \"startedAt\") VALUES ('succeeded', now()) RETURNING id")[0][0])
    a = corpus.story("Alpha Tech", category="technology", first="2026-01-01T12:00:00.000Z", run=run)
    b = corpus.story("Beta World", category="world", first="2026-01-04T12:00:00.000Z")
    corpus.article(left, a)
    corpus.article(right, b)
    corpus.article(unrated, b)
    h.sql(
        "INSERT INTO evidence_sets (\"articleCount\", \"contentHash\", \"distinctPublisherCount\", \"storyId\") VALUES (1, 'x', 1, :s)", s=b)
    es = h.sql("SELECT id FROM evidence_sets")[0][0]
    h.sql(
        'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt") '
        "VALUES (:s, :e, 'student_context', 'v1', 'completed', 'mock', 'm', now(), now())", s=b, e=es)
    ids = lambda **q: sorted(i["title"] for i in get(h, "/stories", **q).json()["items"])  # noqa: E731
    assert ids(category="technology") == ["Alpha Tech"]
    assert ids(q=" beta ") == ["Beta World"]
    assert ids(q="%") == [] and ids(q="_") == [] and ids(q="alpha%") == []  # a title with none of these in it: they are literal
    assert ids(leaning="left") == ["Alpha Tech"] and ids(leaning="right") == ["Beta World"] and ids(leaning="centre") == []
    assert ids(publisher=unrated) == ["Beta World"]
    assert ids(hasAnalysis="true") == ["Beta World"] and ids(hasAnalysis="false") == ["Alpha Tech"]
    assert ids(clusteringRunId=run) == ["Alpha Tech"]
    assert ids(dateFrom="2026-01-02") == ["Beta World"]
    assert ids(dateTo="2026-01-01") == ["Alpha Tech"]  # a date-only bound keeps its whole UTC day; it began at noon
    assert ids(dateTo="2026-01-01T11:00:00Z") == [] and ids(dateTo="2026-01-01T12:00:00.000Z") == ["Alpha Tech"]
    assert ids(dateFrom="2026-01-01", dateTo="2026-01-04") == ["Alpha Tech", "Beta World"]  # a date-only dateTo keeps the whole day
    assert get(h, "/stories", category="technology", leaning="left", q="alpha").json()["total"] == 1


def test_story_title_search_matches_the_text_literally_not_as_a_pattern(h, corpus):  # noqa: F811
    for title in ("100% Rally", "A_B Summit", "AxB Summit", "Back\\Slash Talks"):
        corpus.story(title)
    ids = lambda q: sorted(i["title"] for i in get(h, "/stories", q=q).json()["items"])  # noqa: E731
    assert ids("%") == ["100% Rally"]
    assert ids("_") == ["A_B Summit"]
    assert ids("a_b") == ["A_B Summit"]
    assert ids("\\") == ["Back\\Slash Talks"]


def test_story_count_and_spectrum_count_only_accepted_members(h, corpus):  # noqa: F811
    left, right = corpus.publisher("l.example", leaning="left"), corpus.publisher("r.example", leaning="center")
    s = corpus.story("Mixed")
    corpus.article(left, s)
    corpus.article(left, s)
    corpus.article(right, s, status="pending_review")
    item = get(h, "/stories").json()["items"][0]
    assert item["articleCount"] == 2
    assert item["coverageSpectrum"] == {"left": 2, "centre": 0, "right": 0, "unrated": 0, "total": 2, "blindspot": "left"}


@pytest.mark.parametrize("path,query,error", [
    ("/stories", {"page": "0"}, "page must be a positive integer"),
    ("/stories", {"pageSize": "51"}, "pageSize must be at most 50"),
    ("/stories", {"sort": "nope"}, "sort field must be one of: lastUpdatedAt, firstSeenAt, title"),
    ("/stories", {"sort": "title:up"}, "sort direction must be 'asc' or 'desc'"),
    ("/stories", {"sort": "title:asc:x"}, "sort must be 'field' or 'field:asc|desc'"),
    ("/stories", {"sort": ""}, "sort field must be one of: lastUpdatedAt, firstSeenAt, title"),
    ("/stories", {"sort": ["title", "title"]}, "sort field must be one of: lastUpdatedAt, firstSeenAt, title"),
    ("/stories", {"category": "cooking"}, "category must be one of: politics, business, technology, science, health, world, sports, entertainment"),
    ("/stories", {"dateFrom": "yesterday"}, "dateFrom must be a valid date"),
    ("/stories", {"dateTo": ""}, "dateTo must be a valid date"),
    ("/stories", {"dateFrom": "2026-02-01", "dateTo": "2026-01-01"}, "dateFrom must not be after dateTo"),
    ("/stories", {"page": "x", "sort": "z", "dateTo": "no"}, "page must be a positive integer; sort field must be one of: lastUpdatedAt, firstSeenAt, title; dateTo must be a valid date"),
    ("/stories", {"leaning": "up"}, "leaning must be one of: left, centre, right"),
    ("/stories", {"publisher": "acme"}, "publisher must be a publisher id"),
    ("/stories", {"leaning": "up", "publisher": "acme"}, "leaning must be one of: left, centre, right; publisher must be a publisher id"),
    ("/stories", {"hasAnalysis": "yes"}, "hasAnalysis must be 'true' or 'false'"),
    ("/stories", {"clusteringRunId": "run-1"}, "clusteringRunId must be a clustering run id"),
    ("/articles", {"sort": "title"}, "sort field must be one of: publishedAt"),
    ("/articles", {"category": "world"}, "category must be one of: (none configured)"),
    ("/articles", {"textMode": "html"}, "textMode must be one of: metadata_only, feed_excerpt, api_content, licensed_full_text, manual_fixture"),
    ("/articles", {"leaning": "up"}, "leaning must be one of: left, centre, right"),
])
def test_invalid_input_is_422_with_the_reference_message(h, corpus, path, query, error):  # noqa: F811
    res = get(h, path, **query)
    assert (res.status_code, res.json()) == (422, {"error": error})


def test_a_list_error_is_reported_before_a_reader_filter_error(h, corpus):  # noqa: F811
    res = get(h, "/stories", page="0", leaning="up", hasAnalysis="maybe")
    assert res.json() == {"error": "page must be a positive integer"}


@pytest.mark.parametrize("raw,expected", [
    ("2026-01-04", "2026-01-04T00:00:00.000Z"),
    ("2026-01", "2026-01-01T00:00:00.000Z"),
    ("2026", "2026-01-01T00:00:00.000Z"),
    ("2026-02-31", "2026-03-03T00:00:00.000Z"),  # V8 rolls a day past the month's end over
    ("2026-01-04T10:00:00.5Z", "2026-01-04T10:00:00.500Z"),
    ("2026-01-04T10:00:00.123456Z", "2026-01-04T10:00:00.123Z"),
    ("2026-01-04T10:00:00z", "2026-01-04T10:00:00.000Z"),
    ("2026-01-04t10:00:00Z", "2026-01-04T10:00:00.000Z"),
    ("2026-01-04T10:00+05:30", "2026-01-04T04:30:00.000Z"),
    ("2026-01-04T10:00:00-02:00", "2026-01-04T12:00:00.000Z"),
    ("2026-01-04T24:00Z", "2026-01-05T00:00:00.000Z"),
    ("2026-12-31T23:59:59.999Z", "2026-12-31T23:59:59.999Z"),
])
def test_parse_date_matches_javascript_date_for_iso_forms(raw, expected):
    moment = parse_date(raw)
    assert moment is not None and moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z" == expected


@pytest.mark.parametrize("raw", [
    "", "yesterday", "2026-13-01", "2026-02-32", "2026-00-10", "2026-01-00", "2026-01-04T10:60Z", "2026-01-04T10:00:60Z",
    "2026-01-04T24:00:01Z", "2026-01-04T10:00:00+24:00", "2026-01-04T10:00:00+05", "20260104", "2026-01-04T", "1700000000000",
    "2026-01-04T10:00:00.Z", "2026-01-04T10Z",
])
def test_parse_date_refuses_what_javascript_calls_invalid(raw):
    assert parse_date(raw) is None


@pytest.mark.skipif(shutil.which("node") is None, reason="Node supplies the reference Date parser")
@pytest.mark.parametrize("zone", ["UTC", "Asia/Kolkata", "America/New_York"])
def test_date_filters_match_v8_in_the_server_time_zone(monkeypatch, zone):
    values = [
        "Jan 4 2026", "January 4, 2026", "4 Jan 2026", "12/31/2026", "1/2/26", "2026/1/4",
        "2026-1-4", " 2026-01-04", "2026-01-04\n", "Sun, 04 Jan 2026 10:00:00 GMT",
        "Jan 4 2026 10:00 PST", "4 Jan 2026 10:00 +0530", "2026-01-04 10:00", "2026-01-04T10:00",
        "2026-01-04T10:00+0530", "2026-02-30", "Feb 30 2026", "2026-03-08T02:30", "2026-11-01T01:30",
        "2026-01-04", "2026-01-04T10:00Z", "garbage", "2026-13-01", "2026-01-04T10:60Z", "２０２６-01-04",
        "Jan 4 2026 12:30 PM", "Jan 4 2026 13:30 PM", "Jan 4 2026 10:00:00.123", "Jan 4 2026 24:00",
        "Jan 4 2026 (notes)", "garbage Jan 4 2026", "Jan 4 2026 garbage", "2026-01-04GMT", "+002026-01-04T10:00Z",
        "0", "1", "12", "13", "49", "50", "99", "100", "2026-01-04T24:00:00.0001Z", "2026-1-4T10:00Z",
        "Jan 4 2026\u00a0GMT", "2026-01-04\u2028",
    ]
    script = "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(raw => { const d = new Date(raw); return Number.isNaN(+d) ? null : d.toISOString(); })))"
    expected = json.loads(subprocess.check_output(["node", "-e", script, json.dumps(values)], env={**os.environ, "TZ": zone}, text=True))
    with monkeypatch.context() as patch:
        patch.setenv("TZ", zone)
        time.tzset()
        try:
            for raw, reference in zip(values, expected, strict=True):
                parsed = parse_date(raw)
                actual = parsed.isoformat(timespec="milliseconds").replace("+00:00", "Z") if parsed else None
                assert actual == reference, (zone, raw, actual, reference)
        finally:
            patch.undo()
            time.tzset()


@pytest.mark.parametrize("raw", ["0001-01-01T00:00:00+01:00", "Jan 4 2026 10:00 +" + "9" * 5000])
def test_dates_outside_the_datetime_range_do_not_raise(raw):
    assert parse_date(raw) is None


def test_a_date_only_upper_bound_means_the_end_of_that_utc_day():
    assert parse_date("2026-01-04", end_of_day=True) == datetime(2026, 1, 4, 23, 59, 59, 999000, tzinfo=UTC)
    assert parse_date("2026-01-04T10:00:00Z", end_of_day=True) == datetime(2026, 1, 4, 10, tzinfo=UTC)


def test_a_repeated_param_is_read_as_express_reads_it():
    from tessera.lib.list_query import parse_list_query

    parsed = parse_list_query(QueryParams("sort=title&dateFrom=2026-01-01"), allowed_sort_by=("title",), default_sort_by="title")
    assert (parsed.sort_by, parsed.sort_dir, parsed.date_from) == ("title", "desc", datetime(2026, 1, 1, tzinfo=UTC))


# --- coverage spectrum --------------------------------------------------------------------------

@pytest.mark.parametrize("counts,expected", [
    ([], {"left": 0, "centre": 0, "right": 0, "unrated": 0, "total": 0, "blindspot": None}),
    ([("left", 1)], {"left": 1, "centre": 0, "right": 0, "unrated": 0, "total": 1, "blindspot": None}),  # one rated Article says nothing
    ([("lean_left", 3), ("left", 1)], {"left": 4, "centre": 0, "right": 0, "unrated": 0, "total": 4, "blindspot": "left"}),
    ([("right", 4), ("center", 1)], {"left": 0, "centre": 1, "right": 4, "unrated": 0, "total": 5, "blindspot": "right"}),
    ([("left", 3), ("right", 1)], {"left": 3, "centre": 0, "right": 1, "unrated": 0, "total": 4, "blindspot": None}),  # 75% < 80%
    ([("center", 5)], {"left": 0, "centre": 5, "right": 0, "unrated": 0, "total": 5, "blindspot": None}),  # the centre is never a blindspot
    ([("left", 2), (None, 3)], {"left": 2, "centre": 0, "right": 0, "unrated": 3, "total": 5, "blindspot": None}),  # mostly unrated: an evidence gap
    ([("left", 2), (None, 2)], {"left": 2, "centre": 0, "right": 0, "unrated": 2, "total": 4, "blindspot": "left"}),
])
def test_coverage_spectrum(counts, expected):
    assert build_coverage_spectrum(counts) == expected


# --- story detail -------------------------------------------------------------------------------

def test_story_detail_lists_accepted_articles_oldest_first(h, corpus):  # noqa: F811
    p = corpus.publisher("a.example", name="Alpha Wire", leaning="center")
    s = corpus.story("Detail")
    late = corpus.article(p, s, published="2026-01-05T00:00:00.000Z", title="Late")
    early = corpus.article(p, s, published="2026-01-03T00:00:00.000Z", title="Early")
    corpus.article(p, s, status="pending_review", title="Proposed")
    body = get(h, f"/stories/{s}").json()
    assert [a["id"] for a in body["articles"]] == [early, late]
    assert list(body["articles"][0]) == ["id", "title", "url", "publishedAt", "analysisTextMode", "publisher"]
    assert body["articles"][0]["publisher"] == {"id": p, "name": "Alpha Wire", "domain": "a.example"}
    assert (body["articleCount"], body["coverageSpectrum"]["total"]) == (2, 2)
    assert "analysisText" not in body["articles"][0]


@pytest.mark.parametrize("story_id", ["not-a-uuid", str(uuid.uuid4()), "%20"])
def test_unknown_story_is_404(h, corpus, story_id):  # noqa: F811
    assert (get(h, f"/stories/{story_id}").status_code, get(h, f"/stories/{story_id}").json()) == (404, {"error": "Story not found"})


def test_story_detail_carries_a_panel_for_the_admin_and_the_student_only(h, corpus):  # noqa: F811
    s = corpus.story("Panels")
    assert [k for k in get(h, f"/stories/{s}", sub="user_i").json() if k.endswith("Panel")] == []
    student = get(h, f"/stories/{s}").json()
    assert student["studentPanel"] == {"collectionCount": 0} and "adminPanel" not in student
    admin = get(h, f"/stories/{s}", sub="user_a").json()
    assert admin["adminPanel"] == {"clusteringRun": None, "latestAnalysis": None, "mergeHistory": [], "mergeHistoryTotal": 0}


def test_admin_panel_serialises_whole_rows_in_entity_order(h, corpus):  # noqa: F811
    run = str(h.sql(
        "INSERT INTO clustering_runs (status, \"startedAt\", \"completedAt\", embedded) VALUES ('succeeded', '2026-01-01T00:00:00.123Z', '2026-01-01T00:01:00.000Z', 7) RETURNING id")[0][0])
    s = corpus.story("Admin", run=run)
    other = corpus.story("Merged away")
    es = h.sql("INSERT INTO evidence_sets (\"articleCount\", \"contentHash\", \"distinctPublisherCount\", \"storyId\") VALUES (1, 'x', 1, :s) RETURNING id", s=s)[0][0]
    for status, completed in (("completed", "2026-01-02T00:00:00.000Z"), ("completed", "2026-01-03T00:00:00.000Z"), ("failed", "2026-01-04T00:00:00.000Z")):
        h.sql(
            'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt", "validationResult", "failureCode") '
            "VALUES (:s, :e, 'student_context', 'v1', :st, 'mock', 'm', :c, :c, '{\"claimsReturned\": 2, \"score\": 1.0}', :f)",
            s=s, e=es, st=status, c=completed, f="provider_error" if status == "failed" else None)
    for n in range(12):
        h.sql(
            'INSERT INTO story_merge_records ("survivorStoryId", "mergedStoryId", "mergedStory", articles, "rejectedAssignments", "createdAt") '
            "VALUES (:s, :m, '{\"title\": \"x\"}', '[]', '[]', :c)", s=s, m=other, c=f"2026-02-{n + 1:02d}T00:00:00.000Z")
    panel = get(h, f"/stories/{s}", sub="user_a").json()["adminPanel"]
    assert list(panel) == ["clusteringRun", "latestAnalysis", "mergeHistory", "mergeHistoryTotal"]
    assert list(panel["clusteringRun"]) == [
        "id", "status", "startedAt", "completedAt", "embedded", "considered", "assigned", "heldForReview", "seeded", "unclustered", "storiesCreated", "errorSummary",
    ]
    assert (panel["clusteringRun"]["startedAt"], panel["clusteringRun"]["embedded"]) == ("2026-01-01T00:00:00.123Z", 7)
    assert list(panel["latestAnalysis"]) == [
        "id", "storyId", "evidenceSetId", "lens", "promptVersion", "status", "provider", "model", "triggeredByUserId", "rawResponse",
        "validationResult", "failureCode", "failureMessage", "startedAt", "completedAt",
    ]
    assert (panel["latestAnalysis"]["completedAt"], panel["latestAnalysis"]["status"]) == ("2026-01-03T00:00:00.000Z", "completed")
    assert panel["latestAnalysis"]["validationResult"] == {"claimsReturned": 2, "score": 1}
    assert panel["mergeHistoryTotal"] == 12 and len(panel["mergeHistory"]) == 10
    assert panel["mergeHistory"][0]["createdAt"] == "2026-02-12T00:00:00.000Z"
    assert list(panel["mergeHistory"][0]) == [
        "id", "survivorStoryId", "mergedStoryId", "mergedStory", "articles", "rejectedAssignments", "evidenceSetIds", "generationRunIds", "createdAt",
    ]


def test_student_panel_counts_only_the_callers_briefs(h, corpus):  # noqa: F811
    s = corpus.story("Collected")
    me = h.sql("SELECT id FROM users WHERE \"clerkUserId\" = 'user_s'")[0][0]
    other = h.add_user("user_other")
    for owner in (me, me, other):
        h.sql('INSERT INTO intelligence_briefs ("ownerId", "storyId", title, category) VALUES (:o, :s, \'t\', \'world\')', o=owner, s=s)
    assert get(h, f"/stories/{s}").json()["studentPanel"] == {"collectionCount": 2}


# --- articles -----------------------------------------------------------------------------------

def test_article_list_fields_order_and_filters(h, corpus):  # noqa: F811
    left = corpus.publisher("l.example", name="Left Wire", leaning="left")
    plain = corpus.publisher("p.example", name="Plain Wire")
    s = corpus.story("Listed")
    a1 = corpus.article(left, s, published="2026-01-03T00:00:00.000Z", mode="feed_excerpt")
    a2 = corpus.article(plain, s, published="2026-01-05T12:00:00.000Z")
    corpus.article(plain)  # unclustered: invisible
    body = get(h, "/articles").json()
    assert [i["id"] for i in body["items"]] == [a2, a1] and body["total"] == 2
    assert list(body["items"][0]) == ["id", "title", "url", "publishedAt", "analysisTextMode", "publisher", "publisherLeaning", "story"]
    assert body["items"][0]["publisherLeaning"] is None
    assert body["items"][1]["publisherLeaning"]["rating"] == "left"
    assert list(body["items"][1]["publisherLeaning"]) == ["rating", "label", "band", "source"]
    assert list(body["items"][1]["story"]) == ["id", "slug", "title"]
    ids = lambda **q: [i["id"] for i in get(h, "/articles", **q).json()["items"]]  # noqa: E731
    assert ids(sort="publishedAt:asc") == [a1, a2]
    assert ids(publisher=left) == [a1] and ids(leaning="left") == [a1] and ids(leaning="right") == []
    assert ids(textMode="feed_excerpt") == [a1]
    assert ids(dateFrom="2026-01-04") == [a2] and ids(dateTo="2026-01-03") == [a1]
    assert ids(dateTo="2026-01-05") == [a2, a1]  # a date-only bound keeps its whole UTC day: a2 was published at noon on the 5th
    assert ids(dateTo="2026-01-05T11:00:00Z") == [a1] and ids(dateTo="2026-01-05T12:00:00Z") == [a2, a1]
    assert get(h, "/articles", pageSize=1, page=2).json()["items"][0]["id"] == a1


@pytest.mark.parametrize("terms,mode,served", [
    (terms, mode, terms == "licensed" or (terms == "syndicated_excerpt" and mode == "feed_excerpt"))
    for terms in ("licensed", "syndicated_excerpt", "internal_only", "open_metadata")
    for mode in ("metadata_only", "feed_excerpt", "api_content", "licensed_full_text", "manual_fixture")
])
def test_terms_class_decides_which_text_is_served(h, corpus, terms, mode, served):  # noqa: F811
    p = corpus.publisher("t.example", terms=terms)
    s = corpus.story("Terms")
    a = corpus.article(p, s, mode=mode, text="the body")
    body = get(h, f"/articles/{a}").json()
    assert body["analysisText"] == ("the body" if served else None)
    assert body["publisher"]["termsClass"] == terms


def test_article_detail_shape_leaning_and_related_stories(h, corpus):  # noqa: F811
    p = corpus.publisher("d.example", name="Detail Wire", leaning="lean_right")
    here = corpus.story("Here")
    newest = corpus.story("Newest related", updated="2026-01-20T00:00:00.000Z")
    older = corpus.story("Older related")
    elsewhere = corpus.story("Elsewhere")
    pending_only = corpus.story("Pending only")
    a = corpus.article(p, here)
    for related, when in ((newest, "2026-03-01T00:00:00.000Z"), (older, "2026-02-01T00:00:00.000Z")):
        h.sql('UPDATE stories SET "lastSeenAt" = :w WHERE id = :s', w=when, s=related)
        corpus.article(p, related)
        corpus.article(p, related)  # two members must not repeat the Story
    corpus.article(corpus.publisher("o.example"), elsewhere)
    corpus.article(p, pending_only, status="pending_review")
    body = get(h, f"/articles/{a}").json()
    assert list(body) == ["id", "title", "url", "publishedAt", "analysisTextMode", "publisher", "analysisText", "publisherLeaning", "story", "relatedStories"]
    assert list(body["publisher"]) == ["id", "name", "domain", "termsClass"]
    assert body["publisherLeaning"]["band"] == "right"
    assert body["publisherLeaning"]["source"]["name"] == "AllSides"
    assert [r["id"] for r in body["relatedStories"]] == [newest, older]
    assert body["story"]["id"] == here


def test_related_stories_stop_at_five(h, corpus):  # noqa: F811
    p = corpus.publisher("r.example")
    a = corpus.article(p, corpus.story("Home"))
    for n in range(7):
        corpus.article(p, corpus.story(f"Other {n}"))
    assert len(get(h, f"/articles/{a}").json()["relatedStories"]) == 5


@pytest.mark.parametrize("leaning,source", [("left", None), (None, "allsides"), ("left", "elsewhere"), ("loud", "allsides"), ("", "allsides")])
def test_half_a_leaning_claim_is_unrated(leaning, source):
    # The database's check constraints already refuse these rows; the projection still must not credit one.
    assert to_public_leaning(SimpleNamespace(leaning=leaning, leaningSource=source)) is None


@pytest.mark.parametrize("article_id", ["not-a-uuid", str(uuid.uuid4())])
def test_unknown_article_is_404(h, corpus, article_id):  # noqa: F811
    res = get(h, f"/articles/{article_id}")
    assert (res.status_code, res.json()) == (404, {"error": "Article not found"})


def test_an_unclustered_article_is_404(h, corpus):  # noqa: F811
    assert get(h, f"/articles/{corpus.article(corpus.publisher('u.example'))}").status_code == 404


# --- publishers ---------------------------------------------------------------------------------

def test_publishers_typeahead_matches_the_text_literally_not_as_a_pattern(h, corpus):  # noqa: F811
    s = corpus.story("Covered")
    for n, name in enumerate(["100% Press", "A_B Wire", "AxB Wire", "Back\\Slash"]):
        corpus.article(corpus.publisher(f"lit{n}.example", name=name), s)
    names = lambda q: sorted(i["name"] for i in get(h, "/publishers", q=q).json()["items"])  # noqa: E731
    assert names("%") == ["100% Press"]
    assert names("_") == ["A_B Wire"]
    assert names("a_b") == ["A_B Wire"]
    assert names("\\") == ["Back\\Slash"]


def test_publishers_typeahead_ranks_by_accepted_count_then_name_and_stops_at_ten(h, corpus):  # noqa: F811
    s = corpus.story("Covered")
    names = [f"Wire {chr(ord('A') + n)}" for n in range(12)]
    for n, name in enumerate(names):
        p = corpus.publisher(f"w{n}.example", name=name, leaning="center" if n == 0 else None)
        for _ in range(2 if n == 5 else 1):
            corpus.article(p, s)
    corpus.publisher("firehose.example", name="Wire Firehose")  # no accepted member
    body = get(h, "/publishers", q="wire").json()
    assert list(body) == ["items"]
    assert [i["name"] for i in body["items"]] == ["Wire F", "Wire A", "Wire B", "Wire C", "Wire D", "Wire E", "Wire G", "Wire H", "Wire I", "Wire J"]
    assert list(body["items"][0]) == ["id", "name", "domain", "acceptedArticleCount", "leaning"]
    assert body["items"][0]["acceptedArticleCount"] == 2 and isinstance(body["items"][0]["acceptedArticleCount"], int)
    assert body["items"][1]["leaning"]["rating"] == "center" and body["items"][0]["leaning"] is None
    assert [i["name"] for i in get(h, "/publishers", q="  wire f \t").json()["items"]] == ["Wire F"]  # the query is trimmed
    assert len(get(h, "/publishers").json()["items"]) == 10
