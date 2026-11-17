"""`GET /stories/:id/analysis`: a Story's frozen, cited claims (S01-10, #129).

Expected values are the reference's (`backend/src/routes/generation.ts`, `loadGenerationView` in
`backend/src/generation/runGeneration.ts`), checked cross-stack until 43ce581 by `parity/cases/analysis.toml`.
"""

import pytest

from tests.test_readers import API, Corpus, corpus, get  # noqa: F401
from tests.test_auth import h  # noqa: F401

STUDENT_LENS, INVESTOR_LENS = "student_context", "investor_implication"
MISSING = "00000000-0000-4000-8000-000000000000"


class Frozen:
    """Builds a GenerationRun with its EvidenceSet and claims the way the writer (S01-20) leaves them."""

    def __init__(self, corpus: Corpus) -> None:  # noqa: F811
        self.sql = corpus.h.sql

    def run(self, story, articles, claims=(), lens=STUDENT_LENS, status="completed", completed="2026-01-05T00:00:00.000Z", failure=None) -> str:
        """`articles` are (article id, excerpt) in rank order, evidence ids A1..An; a claim is (type, text, [(evidence id, relationship)])."""
        publishers = len(set(self.sql('SELECT "publisherId" FROM articles WHERE id = ANY(CAST(:ids AS uuid[]))', ids=[a for a, _ in articles])))
        set_id = self.sql(
            'INSERT INTO evidence_sets ("storyId", "contentHash", "articleCount", "distinctPublisherCount") VALUES (:s, :h, :n, :p) RETURNING id',
            s=story, h=f"hash-{completed}-{lens}", n=len(articles), p=publishers,
        )[0][0]
        for rank, (article, excerpt) in enumerate(articles, start=1):
            self.sql(
                'INSERT INTO evidence_set_articles ("evidenceSetId", "articleId", "evidenceId", "articleContentHash", "sourceRank", "selectionReason", '
                '"includedExcerptSnapshot", "titleSnapshot", "urlSnapshot", "publishedAtSnapshot", "analysisTextModeSnapshot", "publisherIdSnapshot", '
                '"publisherNameSnapshot", "publisherDomainSnapshot") '
                "SELECT :set, a.id, :eid, 'h', :rank, 'centroid_rank', :x, a.title, a.url, a.\"publishedAt\", a.\"analysisTextMode\", p.id, p.name, p.domain "
                'FROM articles a JOIN publishers p ON p.id = a."publisherId" WHERE a.id = :a',
                set=set_id, eid=f"A{rank}", rank=rank, x=excerpt, a=article,
            )
        run_id = self.sql(
            'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "failureCode", "startedAt", "completedAt") '
            "VALUES (:s, :e, :l, '2026-09-03', :st, 'mock', 'mock', :f, :c, :c) RETURNING id",
            s=story, e=set_id, l=lens, st=status, f=failure, c=completed,
        )[0][0]
        for order, (claim_type, text, cites) in enumerate(claims):
            claim_id = self.sql(
                'INSERT INTO analysis_claims ("generationRunId", "claimType", text, "displayOrder") VALUES (:r, :t, :x, :o) RETURNING id',
                r=run_id, t=claim_type, x=text, o=order,
            )[0][0]
            for evidence_id, relationship in cites:
                self.sql(
                    'INSERT INTO claim_evidence ("claimId", "evidenceId", "articleId", relationship) VALUES (:c, :e, :a, :r)',
                    c=claim_id, e=evidence_id, a=articles[0][0], r=relationship,
                )
        return str(run_id)


@pytest.fixture
def story(corpus):  # noqa: F811
    """A Story with two accepted Articles from two Publishers, and the ids a run is built over."""
    a, b = corpus.publisher("a.example", name="Alpha Wire"), corpus.publisher("b.example", name="Beta Post")
    story_id = corpus.story("Chips")
    first = corpus.article(a, story_id, published="2026-01-03T10:00:00.123456Z", title="Alpha on chips")
    second = corpus.article(b, story_id, published="2026-01-04T00:00:00.000Z", title="Beta on chips")
    return SimpleStory(story_id, first, second, Frozen(corpus), corpus)


class SimpleStory:
    def __init__(self, id, first, second, frozen, corpus) -> None:
        self.id, self.first, self.second, self.frozen, self.corpus = id, first, second, frozen, corpus

    def run(self, claims=(), **kw) -> str:
        return self.frozen.run(self.id, [(self.first, "alpha excerpt"), (self.second, "beta excerpt")], claims, **kw)


def analysis(h, story_id, sub="user_s", **params):  # noqa: F811
    return get(h, f"/stories/{story_id}/analysis", sub=sub, **params)


# --- access and refusals ------------------------------------------------------------------------

def test_signed_out_is_401_and_every_role_may_ask(h, story):  # noqa: F811
    assert analysis(h, story.id, sub=None).status_code == 401
    assert analysis(h, story.id, sub="user_s").status_code == 200
    assert analysis(h, story.id, sub="user_i").status_code == 200
    assert analysis(h, story.id, sub="user_a", lens=STUDENT_LENS).status_code == 200


@pytest.mark.parametrize("story_id", ["not-a-uuid", MISSING])
def test_an_unknown_story_is_404(h, story, story_id):  # noqa: F811
    res = analysis(h, story_id)
    assert (res.status_code, res.json()) == (404, {"error": "Story not found"})


def test_a_reader_cannot_choose_a_lens_and_an_admin_must_name_a_real_one(h, story):  # noqa: F811
    own = {"error": "Your Lens is derived from your role and cannot be chosen"}
    needed = {"error": "lens must be one of: student_context, investor_implication"}
    for sub in ("user_s", "user_i"):
        for lens in (STUDENT_LENS, INVESTOR_LENS, "", "nope"):
            res = analysis(h, story.id, sub=sub, lens=lens)
            assert (res.status_code, res.json()) == (422, own)
    for params in ({}, {"lens": ""}, {"lens": "nope"}, {"lens": [STUDENT_LENS, STUDENT_LENS]}):
        res = analysis(h, story.id, sub="user_a", **params)
        assert (res.status_code, res.json()) == (422, needed)
    # Express reads `lens[]=x` as an array: a Lens was supplied, and it is not a string.
    assert analysis(h, story.id, sub="user_s", **{"lens[]": STUDENT_LENS}).json() == own


def test_the_lens_is_checked_after_the_story_exists(h, story):  # noqa: F811
    assert analysis(h, MISSING, sub="user_s", lens=STUDENT_LENS).status_code == 404


@pytest.mark.parametrize("key", ["[lens]", "[lens]tail"])
def test_express_wrapped_lens_keys_keep_role_and_duplicate_validation(h, story, key):  # noqa: F811
    assert analysis(h, story.id, sub="user_s", **{key: STUDENT_LENS}).status_code == 422
    assert analysis(h, story.id, sub="user_i", **{key: INVESTOR_LENS}).status_code == 422
    assert analysis(h, story.id, sub="user_a", **{key: STUDENT_LENS}).status_code == 200
    assert analysis(h, story.id, sub="user_a", **{"lens": STUDENT_LENS, key: INVESTOR_LENS}).status_code == 422
    assert analysis(h, story.id, sub="user_a", **{key + "[]": STUDENT_LENS}).status_code == 422


# --- which run is chosen --------------------------------------------------------------------------

def test_no_run_is_null(h, story):  # noqa: F811
    res = analysis(h, story.id)
    assert (res.status_code, res.json()) == (200, None)


def test_a_story_with_no_accepted_member_is_null_even_with_a_completed_run(h, story):  # noqa: F811
    story.run([("consensus", "agreed", [("A1", "supports")])])
    story.corpus.h.sql("UPDATE articles SET \"storyAssignmentStatus\" = 'pending_review' WHERE \"storyId\" = :s", s=story.id)
    assert analysis(h, story.id).json() is None


def test_the_latest_completed_run_for_the_lens_is_served(h, story):  # noqa: F811
    old = story.run([("consensus", "old", [("A1", "supports")])], completed="2026-01-05T00:00:00.000Z")
    new = story.run([("consensus", "new", [("A1", "supports")])], completed="2026-01-06T00:00:00.000Z")
    story.run([("consensus", "failed, and newest", [("A1", "supports")])], completed="2026-01-07T00:00:00.000Z", status="failed", failure="below_claim_floor")
    story.run([("consensus", "other lens", [("A1", "supports")])], completed="2026-01-08T00:00:00.000Z", lens=INVESTOR_LENS)
    body = analysis(h, story.id).json()
    assert (body["id"], body["claims"][0]["text"]) == (new, "new")
    assert old != new


def test_a_story_with_only_refused_runs_reads_as_none(h, story):  # noqa: F811
    story.run(status="failed", failure="invalid_citations")
    assert analysis(h, story.id).json() is None


def test_each_role_reads_its_own_lens_and_an_admin_the_one_it_names(h, story):  # noqa: F811
    student = story.run([("consensus", "for students", [("A1", "supports")])], lens=STUDENT_LENS)
    investor = story.run([("consensus", "for investors", [("A1", "supports")])], lens=INVESTOR_LENS)
    assert analysis(h, story.id, sub="user_s").json()["id"] == student
    assert analysis(h, story.id, sub="user_i").json()["id"] == investor
    assert analysis(h, story.id, sub="user_a", lens=STUDENT_LENS).json()["id"] == student
    assert analysis(h, story.id, sub="user_a", lens=INVESTOR_LENS).json()["id"] == investor


# --- the view -----------------------------------------------------------------------------------

def test_the_view_has_the_reference_shape(h, story):  # noqa: F811
    run = story.run([
        ("consensus", "Both say it.", [("A2", "supports"), ("A1", "supports")]),
        ("student_context", "Why it matters.", [("A1", "supports")]),
    ])
    body = analysis(h, story.id).json()
    assert list(body) == [
        "id", "storyId", "lens", "promptVersion", "status", "failureCode", "articleCount", "distinctPublisherCount", "evidence", "claims", "completedAt",
    ]
    assert (body["id"], body["storyId"], body["lens"], body["promptVersion"], body["status"], body["failureCode"]) == (
        run, story.id, STUDENT_LENS, "2026-09-03", "completed", None,
    )
    assert (body["articleCount"], body["distinctPublisherCount"], body["completedAt"]) == (2, 2, "2026-01-05T00:00:00.000Z")
    first = body["evidence"][0]
    assert list(first) == ["evidenceId", "articleId", "title", "url", "publishedAt", "sourceRank", "selectionReason", "excerpt", "publisher"]
    assert (first["evidenceId"], first["articleId"], first["title"], first["sourceRank"], first["selectionReason"]) == ("A1", story.first, "Alpha on chips", 1, "centroid_rank")
    assert first["publishedAt"] == "2026-01-03T10:00:00.123Z" and first["excerpt"] == "alpha excerpt"
    assert first["publisher"] == {"id": first["publisher"]["id"], "name": "Alpha Wire", "domain": "a.example"}
    assert [e["evidenceId"] for e in body["evidence"]] == ["A1", "A2"]
    # A claim's citations come back in evidence-rank order, whatever order they were stored in; claims in displayOrder.
    assert [list(c) for c in body["claims"]] == [["id", "claimType", "text", "citations", "citationSides"]] * 2
    assert [(c["claimType"], c["citations"], c["citationSides"]) for c in body["claims"]] == [
        ("consensus", ["A1", "A2"], None), ("student_context", ["A1"], None),
    ]
    assert "reused" not in body


def test_citations_sort_by_evidence_rank_not_by_the_letters_of_the_ids(h, corpus):  # noqa: F811
    story_id = corpus.story("Ten")
    articles = []
    for n in range(10):
        articles.append((corpus.article(corpus.publisher(f"p{n}.example"), story_id, published=f"2026-01-04T{n:02d}:00:00.000Z"), f"x{n}"))
    Frozen(corpus).run(story_id, articles, [("consensus", "c", [("A10", "supports"), ("A2", "supports")])])
    assert analysis(h, story_id).json()["claims"][0]["citations"] == ["A2", "A10"]


@pytest.mark.parametrize(
    ("terms", "mode", "served"),
    [
        ("licensed", "feed_excerpt", True),
        ("licensed", "metadata_only", True),
        ("syndicated_excerpt", "feed_excerpt", True),
        ("syndicated_excerpt", "api_content", False),
        ("internal_only", "feed_excerpt", False),
        ("open_metadata", "licensed_full_text", False),
    ],
)
def test_a_frozen_excerpt_is_served_only_where_the_terms_class_clears_it_now(h, corpus, terms, mode, served):  # noqa: F811
    other = corpus.publisher("other.example")
    mine = corpus.publisher("mine.example", terms=terms)
    story_id = corpus.story("Rights")
    a, b = corpus.article(mine, story_id, mode=mode), corpus.article(other, story_id)
    Frozen(corpus).run(story_id, [(a, "the frozen words"), (b, "other words")], [("consensus", "c", [("A1", "supports")])])
    evidence = analysis(h, story_id).json()["evidence"]
    assert (evidence[0]["excerpt"], evidence[1]["excerpt"]) == ("the frozen words" if served else None, "other words")


def test_the_excerpt_is_the_snapshot_not_the_live_article(h, story):  # noqa: F811
    story.run([("consensus", "c", [("A1", "supports")])])
    story.corpus.h.sql("UPDATE articles SET title = 'Renamed', \"analysisText\" = 'rewritten' WHERE id = :a", a=story.first)
    first = analysis(h, story.id).json()["evidence"][0]
    assert (first["title"], first["excerpt"]) == ("Alpha on chips", "alpha excerpt")


# --- the invariant, a second time -----------------------------------------------------------------

def test_a_claim_citing_only_an_id_outside_its_evidence_set_is_not_returned(h, story):  # noqa: F811
    story.run([
        ("consensus", "Cites something that is not in the set.", [("A9", "supports")]),
        ("source_specific", "Cites nothing.", []),
        ("consensus", "Cites a real id.", [("A1", "supports")]),
    ])
    claims = analysis(h, story.id).json()["claims"]
    assert [c["text"] for c in claims] == ["Cites a real id."]


def test_a_claim_with_one_valid_and_one_unresolved_citation_keeps_only_the_valid_one(h, story):  # noqa: F811
    story.run([("consensus", "Mostly cited.", [("A1", "supports"), ("A7", "supports")])])
    assert analysis(h, story.id).json()["claims"][0]["citations"] == ["A1"]


def test_an_evidence_id_in_another_runs_set_does_not_resolve(h, story):  # noqa: F811
    # A run frozen over one Article has no A2, even though the Story's other run does.
    story.frozen.run(story.id, [(story.first, "only one")], [("consensus", "c", [("A2", "supports")])], completed="2026-02-01T00:00:00.000Z")
    assert analysis(h, story.id).json()["claims"] == []


# --- contradictions ---------------------------------------------------------------------------------

def test_a_contradiction_reports_both_sides_in_supports_then_contradicts_order(h, story):  # noqa: F811
    story.run([("contradiction", "They disagree.", [("A2", "contradicts"), ("A1", "supports")])])
    claim = analysis(h, story.id).json()["claims"][0]
    assert claim["citations"] == ["A1", "A2"]
    assert claim["citationSides"] == [
        {"relationship": "supports", "citations": ["A1"]},
        {"relationship": "contradicts", "citations": ["A2"]},
    ]


def test_a_contradiction_without_both_sides_or_with_unrecorded_polarity_has_no_sides(h, story):  # noqa: F811
    story.run([
        ("contradiction", "One side only.", [("A1", "supports"), ("A2", "supports")]),
        ("contradiction", "Earlier analysis.", [("A1", None), ("A2", None)]),
        ("contradiction", "Half recorded.", [("A1", "supports"), ("A2", None)]),
        ("consensus", "Not a contradiction.", [("A1", "supports"), ("A2", "supports")]),
    ])
    assert [c["citationSides"] for c in analysis(h, story.id).json()["claims"]] == [None, None, None, None]


def test_a_contradiction_loses_its_sides_when_a_side_loses_its_only_citation(h, story):  # noqa: F811
    story.run([("contradiction", "Dangling.", [("A1", "supports"), ("A9", "contradicts")])])
    claim = analysis(h, story.id).json()["claims"][0]
    assert (claim["citations"], claim["citationSides"]) == (["A1"], None)


# --- corrupt provenance -------------------------------------------------------------------------------

def test_a_run_whose_snapshots_are_missing_fails_closed_with_a_sanitized_500(h, story):  # noqa: F811
    story.run([("consensus", "c", [("A1", "supports")])])
    story.corpus.h.sql(
        'UPDATE evidence_set_articles SET "titleSnapshot" = NULL, "urlSnapshot" = NULL, "publishedAtSnapshot" = NULL, "analysisTextModeSnapshot" = NULL, '
        '"publisherIdSnapshot" = NULL, "publisherNameSnapshot" = NULL, "publisherDomainSnapshot" = NULL'
    )
    res = analysis(h, story.id)
    assert res.status_code == 500 and "snapshot" not in res.text
