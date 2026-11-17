"""The Student and Admin dashboards and the Admin publishers register (S01-13, #132).

Ports of `backend/tests/dashboard.test.ts` and `adminConsole.test.ts`; expected values are theirs. The Investor dashboard
is #135's. `parity/cases/dashboard.toml` compared the same handlers with Express until 43ce581 on a restored copy of the corpus.
"""

import pytest

from tessera.clustering.config import recency_window_hours
from tessera.settings import Settings
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_readers import Corpus, get


@pytest.fixture
def corpus(h):  # noqa: F811
    for sub, role in (("user_s", "student"), ("user_i", "investor"), ("user_a", "admin")):
        h.add_user(sub, role=role)
    return Corpus(h)


def student_id(h) -> str:  # noqa: F811
    return str(h.sql("SELECT id FROM users WHERE \"clerkUserId\" = 'user_s'")[0][0])


# --- access: 401 signed out, 403 for another role, per handler ---------------------------------

@pytest.mark.parametrize(
    ("path", "role_sub"),
    [("/dashboard/student", "user_s"), ("/dashboard/admin", "user_a"), ("/admin/publishers", "user_a")],
)
def test_each_handler_is_401_signed_out_403_to_other_roles_and_open_to_its_own(h, corpus, path, role_sub):  # noqa: F811
    assert get(h, path, sub=None).status_code == 401
    others = [sub for sub in ("user_s", "user_i", "user_a") if sub != role_sub]
    assert [get(h, path, sub=sub).status_code for sub in others] == [403, 403]
    assert get(h, path, sub=role_sub).status_code == 200


# --- /dashboard/student --------------------------------------------------------------------------

def test_the_student_dashboard_lists_their_briefs_newest_first_and_never_anyone_elses(h, corpus):  # noqa: F811
    story = corpus.story("Brief story", category="technology")
    me, other = student_id(h), h.add_user("user_other", role="student")
    for owner, title, updated in ((me, "Older Brief", "2026-01-01T00:00:00Z"), (me, "Study Brief", "2026-02-01T00:00:00Z"), (other, "Not mine", "2026-03-01T00:00:00Z")):
        h.sql(
            'INSERT INTO intelligence_briefs (title, category, "storyId", "ownerId", "updatedAt") VALUES (:t, :c, :s, :o, :u)',
            t=title, c="technology", s=story, o=owner, u=updated,
        )
    body = get(h, "/dashboard/student").json()
    assert list(body) == ["role", "studyCollections", "flashcards"]
    assert [(b["title"], b["category"], list(b)) for b in body["studyCollections"]] == [
        ("Study Brief", "technology", ["id", "title", "category"]),
        ("Older Brief", "technology", ["id", "title", "category"]),
    ]
    assert body["flashcards"] == {"totalCount": 0, "dueCount": 0, "nextDueAt": None}


def _card(h, owner, due, cited: bool, story, publisher):  # noqa: F811
    """A Flashcard on the generation `story` froze; `cited` gives it a citation inside that EvidenceSet."""
    article = Corpus(h).article(publisher, story)
    evidence_set = str(h.sql(
        'INSERT INTO evidence_sets ("storyId", "contentHash", "articleCount", "distinctPublisherCount") VALUES (:s, :h, 1, 1) RETURNING id',
        s=story, h="0" * 64,
    )[0][0])
    h.sql(
        'INSERT INTO evidence_set_articles ("evidenceSetId", "articleId", "evidenceId", "articleContentHash", "sourceRank", "selectionReason", "includedExcerptSnapshot") '
        "VALUES (:e, :a, 'A1', :h, 1, 'centroid_rank', 'excerpt')",
        e=evidence_set, a=article, h="0" * 64,
    )
    card = str(h.sql(
        'INSERT INTO flashcards ("ownerId", "evidenceSetId", question, answer, "dueAt") VALUES (:o, :e, \'q\', \'a\', :d) RETURNING id',
        o=owner, e=evidence_set, d=due,
    )[0][0])
    # A citation naming an evidence id the set does not hold is the damaged row the predicate exists to hide.
    h.sql('INSERT INTO flashcard_citations ("flashcardId", "evidenceId", "articleId") VALUES (:f, :e, :a)', f=card, e="A1" if cited else "A9", a=article)


def test_the_study_summary_counts_only_cards_whose_citation_resolves(h, corpus):  # noqa: F811
    publisher, story, me = corpus.publisher("cards.example"), corpus.story("Cards"), student_id(h)
    _card(h, me, "2000-01-01T00:00:00Z", True, story, publisher)    # due
    _card(h, me, "2999-01-01T00:00:00.123Z", True, story, publisher)  # upcoming: sets nextDueAt
    _card(h, me, "2000-01-01T00:00:00Z", False, story, publisher)   # broken citation: invisible
    assert get(h, "/dashboard/student").json()["flashcards"] == {
        "totalCount": 2, "dueCount": 1, "nextDueAt": "2999-01-01T00:00:00.123Z",
    }


# --- /admin/publishers ---------------------------------------------------------------------------

@pytest.mark.parametrize("page", ["0", "-1", "1.5", "wrong"])
def test_publishers_page_must_be_a_positive_integer(h, corpus, page):  # noqa: F811
    res = get(h, "/admin/publishers", sub="user_a", page=page)
    assert (res.status_code, res.json()) == (422, {"error": "page must be a positive integer"})


def test_publishers_page_size_is_20_and_the_widest_row_is_corpus_wide(h, corpus):  # noqa: F811
    for i in range(25):
        corpus.publisher(f"ch07-press-{i}.example", name=f"Chapter 07 Press {i}")
    widest = corpus.publisher("ch07-widest.example", name="Chapter 07 Widest")
    for _ in range(12):
        corpus.article(widest)
    first = get(h, "/admin/publishers", sub="user_a").json()
    assert list(first) == ["page", "pageSize", "total", "totalPages", "corpusWidestArticleCount", "q", "items"]
    assert (first["page"], first["pageSize"], first["total"], first["totalPages"]) == (1, 20, 26, 2)
    assert first["corpusWidestArticleCount"] == 12 and first["q"] == "" and len(first["items"]) == 20
    assert list(first["items"][0]) == ["id", "name", "domain", "termsClass", "leaning", "articleCount"]
    second = get(h, "/admin/publishers", sub="user_a", page="2").json()
    assert (second["page"], second["total"], second["corpusWidestArticleCount"], len(second["items"])) == (2, 26, 12, 6)
    assert not {p["id"] for p in first["items"]} & {p["id"] for p in second["items"]}
    only = get(h, "/admin/publishers", sub="user_a", q="  chAPTER 07 wiDEST ").json()
    assert (only["total"], only["totalPages"], only["q"]) == (1, 1, "chAPTER 07 wiDEST")
    assert (only["items"][0]["id"], only["items"][0]["articleCount"]) == (widest, 12)


def test_publishers_search_matches_the_text_literally_not_as_a_pattern(h, corpus):  # noqa: F811
    for n, name in enumerate(["100% Press", "A_B Wire", "AxB Wire", "Back\\Slash"]):
        corpus.publisher(f"lit{n}.example", name=name)
    names = lambda q: sorted(p["name"] for p in get(h, "/admin/publishers", sub="user_a", q=q).json()["items"])  # noqa: E731
    assert names("%") == ["100% Press"]
    assert names("_") == ["A_B Wire"]
    assert names("a_b") == ["A_B Wire"]
    assert names("\\") == ["Back\\Slash"]
    assert names("axb wire") == ["AxB Wire"]  # case-insensitive as before


def test_publishers_serves_the_rating_with_its_source_and_null_for_the_unrated(h, corpus):  # noqa: F811
    rated = corpus.publisher("foxnews.com", name="Fox News", leaning="right")
    plain = corpus.publisher("operator-press.example", name="Operator Press")
    items = {p["id"]: p for p in get(h, "/admin/publishers", sub="user_a").json()["items"]}
    assert items[plain] == {"id": plain, "name": "Operator Press", "domain": "operator-press.example", "termsClass": "licensed", "leaning": None, "articleCount": 0}
    assert items[rated]["leaning"] == {
        "rating": "right", "label": "Right", "band": "right",
        "source": {**items[rated]["leaning"]["source"], "name": "AllSides", "licence": "CC BY-NC 4.0"},
    }


def test_publishers_ignores_a_repeated_q_like_express(h, corpus):  # noqa: F811
    corpus.publisher("needle.example", name="Needle Daily")
    corpus.publisher("hay.example", name="Hay Daily")
    res = h.client.get("/api/v1/admin/publishers?q=needle&q=hay", headers=h.headers("user_a")).json()
    assert (res["q"], res["total"]) == ("", 2)


@pytest.mark.parametrize(
    ("query", "status", "fields"),
    [
        ("page[]=2", 200, {"page": 2, "q": ""}),
        ("page[0]=2", 200, {"page": 2, "q": ""}),
        ("page[]=0", 422, {"error": "page must be a positive integer"}),
        ("page[x]=2", 422, {"error": "page must be a positive integer"}),
        ("q=needle&q[]=hay", 200, {"page": 1, "q": "", "total": 2}),
    ],
)
def test_publishers_preserves_express_bracketed_query_parameters(h, corpus, query, status, fields):  # noqa: F811
    corpus.publisher("needle.example", name="Needle Daily")
    corpus.publisher("hay.example", name="Hay Daily")
    res = h.client.get(f"/api/v1/admin/publishers?{query}", headers=h.headers("user_a"))
    assert res.status_code == status
    body = res.json()
    assert {key: body[key] for key in fields} == fields


# --- /dashboard/admin ----------------------------------------------------------------------------

def test_the_admin_dashboard_payload_keys_and_user_counts(h, corpus):  # noqa: F811
    body = get(h, "/dashboard/admin", sub="user_a").json()
    assert list(body) == [
        "role", "userCounts", "corpusCounts", "connectors", "ingestionRuns", "clusteringRuns", "entityResolutionRuns",
        "promptClaimCountRange", "promptTemplates",
    ]
    assert body["userCounts"] == {"student": 1, "investor": 1, "admin": 1}
    assert body["promptClaimCountRange"] == {"min": 2, "max": 8}
    assert "publishers" not in body  # the register is its own paginated read


def test_the_admin_dashboard_lists_connectors_by_name_with_the_selected_fields_only(h, corpus):  # noqa: F811
    h.sql("INSERT INTO ingestion_connectors (name, kind, endpoint, enabled) VALUES ('Operator RSS', 'rss', 'https://operator.example/feed.xml', false), ('Alpha RSS', 'rss', 'https://alpha.example/feed.xml', true)")
    connectors = get(h, "/dashboard/admin", sub="user_a").json()["connectors"]
    assert [c["name"] for c in connectors] == ["Alpha RSS", "Operator RSS"]
    assert list(connectors[1]) == ["id", "name", "kind", "endpoint", "feedProvidesFullText", "enabled"]
    assert (connectors[1]["kind"], connectors[1]["feedProvidesFullText"], connectors[1]["enabled"]) == ("rss", None, False)


def test_ingestion_runs_are_newest_first_without_the_cursor_and_flag_whether_their_articles_are_linked(h, corpus):  # noqa: F811
    publisher = corpus.publisher("runs.example")
    linked = str(h.sql(
        "INSERT INTO ingestion_runs (status, \"startedAt\", \"connectorName\", inserted, cursor) VALUES ('succeeded', '2026-02-01T00:00:00Z', 'Linked feed', 1, 'secret') RETURNING id"
    )[0][0])
    enriching = str(h.sql(
        "INSERT INTO ingestion_runs (status, \"startedAt\", enriched) VALUES ('succeeded', '2026-01-02T00:00:00Z', 1) RETURNING id"
    )[0][0])
    ancient = str(h.sql(
        "INSERT INTO ingestion_runs (status, \"startedAt\", \"connectorName\", inserted) VALUES ('succeeded', '2026-01-01T00:00:00Z', 'Ancient connector', 5) RETURNING id"
    )[0][0])
    article = corpus.article(publisher)
    h.sql('UPDATE articles SET "ingestionRunId" = :r WHERE id = :a', r=linked, a=article)
    h.sql('INSERT INTO ingestion_run_enrichments ("runId", "articleId") VALUES (:r, :a)', r=enriching, a=article)
    runs = get(h, "/dashboard/admin", sub="user_a").json()["ingestionRuns"]
    assert [(r["id"], r["articlesLinked"]) for r in runs] == [(linked, True), (enriching, True), (ancient, False)]
    assert list(runs[0]) == [
        "id", "connectorId", "connectorName", "status", "startedAt", "completedAt", "discovered", "inserted", "enriched",
        "duplicate", "rejectedByPolicy", "failed", "errorSummary", "articlesLinked",
    ]
    assert runs[0]["startedAt"] == "2026-02-01T00:00:00.000Z"
    assert runs[1]["connectorName"] == "Deleted connector"  # a run whose connector is gone is named, not blank


def test_clustering_and_resolution_runs_are_served_whole(h, corpus):  # noqa: F811
    h.sql("INSERT INTO clustering_runs (status, \"startedAt\") VALUES ('succeeded', '2026-01-01T00:00:00Z')")
    h.sql("INSERT INTO entity_resolution_runs (status, \"startedAt\", promoted) VALUES ('succeeded', '2026-01-01T00:00:00Z', 3)")
    body = get(h, "/dashboard/admin", sub="user_a").json()
    assert list(body["clusteringRuns"][0]) == [
        "id", "status", "startedAt", "completedAt", "embedded", "considered", "assigned", "heldForReview", "seeded", "unclustered",
        "storiesCreated", "errorSummary",
    ]
    assert list(body["entityResolutionRuns"][0]) == [
        "id", "status", "startedAt", "completedAt", "annotationsRead", "articlesRead", "considered", "promoted", "belowFloor",
        "demoted", "edgesBuilt", "merged", "proposed", "errorSummary",
    ]
    assert body["entityResolutionRuns"][0]["promoted"] == 3


def test_prompt_templates_carry_how_many_generation_runs_they_wrote(h, corpus):  # noqa: F811
    h.sql('DELETE FROM prompt_templates')
    story = corpus.story("Prompted")
    evidence_set = str(h.sql(
        'INSERT INTO evidence_sets ("storyId", "contentHash", "articleCount", "distinctPublisherCount") VALUES (:s, :h, 0, 0) RETURNING id',
        s=story, h="0" * 64,
    )[0][0])
    h.sql(
        "INSERT INTO prompt_templates (version, params, \"isCurrent\", \"createdAt\") VALUES "
        "('v1', '{\"tone\": \"plain\"}', false, '2026-01-01T00:00:00Z'), ('v2', '{\"tone\": \"dry\"}', true, '2026-02-01T00:00:00Z')"
    )
    for version in ("v1", "v1"):
        h.sql(
            'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt") '
            "VALUES (:s, :e, 'student_context', :v, 'completed', 'mock', 'mock', now(), now())",
            s=story, e=evidence_set, v=version,
        )
    templates = get(h, "/dashboard/admin", sub="user_a").json()["promptTemplates"]
    assert [(t["version"], t["isCurrent"], t["generationRunCount"]) for t in templates] == [("v2", True, 0), ("v1", False, 2)]
    assert list(templates[0]) == ["id", "version", "params", "isCurrent", "createdAt", "generationRunCount"]
    assert templates[0]["params"] == {"tone": "dry"}


def test_corpus_counts_state_every_mode_and_agree_with_a_direct_count(h, corpus):  # noqa: F811
    publisher, story = corpus.publisher("counts.example"), corpus.story("Counted")
    corpus.article(publisher, story, mode="manual_fixture")
    corpus.article(publisher, story, status="pending_review", mode="feed_excerpt")
    corpus.article(publisher, None, mode="metadata_only")
    counts = get(h, "/dashboard/admin", sub="user_a").json()["corpusCounts"]
    assert list(counts) == [
        "analysisModes", "stories", "assignments", "publishers", "entities", "entityEdges", "mergeProposalsOutstanding", "users",
        "recencyWindowHours",
    ]
    assert counts["analysisModes"] == [
        {"mode": "metadata_only", "articleCount": 1, "clusteredCount": 0},
        {"mode": "feed_excerpt", "articleCount": 1, "clusteredCount": 0},
        {"mode": "api_content", "articleCount": 0, "clusteredCount": 0},
        {"mode": "licensed_full_text", "articleCount": 0, "clusteredCount": 0},
        {"mode": "manual_fixture", "articleCount": 1, "clusteredCount": 1},
    ]
    assert counts["stories"] == {"total": 1, "curated": 1, "insideRecencyWindow": 0}
    assert counts["assignments"] == {"autoAccepted": 1, "pendingReview": 1, "unassigned": 1}
    assert counts["publishers"] == 1
    assert counts["users"] == [
        {"role": "student", "active": 1, "inactive": 0}, {"role": "investor", "active": 1, "inactive": 0}, {"role": "admin", "active": 1, "inactive": 0},
    ]
    assert counts["recencyWindowHours"] == 168


def test_corpus_counts_are_served_from_the_cache_while_it_holds_them(h, corpus):  # noqa: F811
    first = get(h, "/dashboard/admin", sub="user_a").json()["corpusCounts"]["publishers"]
    corpus.publisher("late.example")
    assert get(h, "/dashboard/admin", sub="user_a").json()["corpusCounts"]["publishers"] == first  # inside the 60s TTL


# --- CLUSTERING_RECENCY_WINDOW_HOURS: the reference's `envNumber` -------------------------------------

@pytest.mark.parametrize(("raw", "expected"), [("", 168), ("  ", 168), ("24", 24), ("1.5", 1.5), ("8760", 8760)])
def test_recency_window_reads_any_number_in_range(raw, expected):
    assert recency_window_hours(raw) == expected


@pytest.mark.parametrize("raw", ["0", "8761", "abc", "Infinity", "-3"])
def test_recency_window_outside_its_range_stops_startup(raw, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    monkeypatch.setenv("REDIS_URL", "redis://x")
    monkeypatch.setenv("CLUSTERING_RECENCY_WINDOW_HOURS", raw)
    with pytest.raises(ValueError, match="CLUSTERING_RECENCY_WINDOW_HOURS"):
        Settings(_env_file=None)
