"""The clustering pass, review queue and merge (S01-21, #140), against real Postgres. Ports of the matching groups of
`backend/tests/clustering.test.ts`: the fixtures, the thresholds and the expected outcomes are the reference's.

Similarity is the behaviour under test, so the vectors are the fixture. An axis vector rotated by `off_axis` radians inside its own
two-dimensional plane has cosine similarity cos(off_axis) with the plane's axis vector and 0 with every other plane, so a test says
"this pair is a match" or "this pair sits inside the review band" as an angle. (Mock vectors are hash-random: two texts score about 0.)
`parity/test_clustering_pass.py` runs the reference's pass and this one on one clone."""

import math
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sentry_sdk

from tessera.clustering.config import DEFAULT_STORY_CATEGORY, STORY_NAMING_TIMEOUT_MS, review_threshold
from tessera.clustering.run import ClusteringDeps, cosine_similarity, likely_matches, make_candidate, run_clustering
from tessera.error_tracking import init_error_tracking
from tessera.settings import Settings
from tessera.embeddings import EMBEDDING_DIMENSIONS, MockEmbeddingProvider, to_vector_literal
from tessera.generation.evidence import truncate_ms
from tessera.synthesis import MockSynthesisProvider, SynthesisRequest
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_readers import API
from tests.conftest import SENTRY_STUB_DSN

SIMILARITY = 0.85
REVIEW = review_threshold(SIMILARITY)
BELOW_REVIEW = math.acos(REVIEW - 0.1)


def axis_vector(plane: int, off_axis: float = 0.0) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[plane * 2] = math.cos(off_axis)
    vector[plane * 2 + 1] = math.sin(off_axis)
    return vector


def in_review_band(fraction: float) -> float:
    """An angle `fraction` of the way from the review floor to the auto-accept ceiling."""
    return math.acos(REVIEW + fraction * (SIMILARITY - REVIEW))


ANCHOR = truncate_ms(datetime.now(UTC))  # one "now" for every fixture, so a Story's span can equal its members' to the millisecond


def hours_ago(hours: float) -> datetime:
    return ANCHOR - timedelta(hours=hours)


class StubEmbedder:
    """Answers from a token in the text and refuses anything it was not told about; records every request's size."""

    def __init__(self, by_token: dict[str, list[float]] | None = None) -> None:
        self.by_token, self.requests = by_token or {}, []

    def embed(self, text: str, kind: str = "passage") -> list[float]:
        for token, vector in self.by_token.items():
            if token in text:
                return vector
        raise AssertionError(f"StubEmbedder was asked to embed unexpected text: {text[:80]}")

    def embed_batch(self, texts: list[str], kind: str = "passage") -> list[list[float]]:
        assert kind == "passage"
        self.requests.append(len(texts))
        return [self.embed(text, kind) for text in texts]


class FailingEmbedder:
    def embed(self, text, kind="passage"):
        raise RuntimeError("429 rate limited")

    embed_batch = embed


class StubNamer:
    """Records every call; `answers` is what the provider returns, in order, and running out is a thrown error."""

    def __init__(self, answers: list[str] | None = None) -> None:
        self.answers, self.requests = answers or [], []

    def complete(self, request: SynthesisRequest) -> str:
        self.requests.append(request)
        if len(self.requests) > len(self.answers):
            raise RuntimeError(f"StubNamer had no answer for call {len(self.requests)}")
        return self.answers[len(self.requests) - 1]


def naming(title: str, category: str) -> str:
    import json
    return json.dumps({"title": title, "category": category})


class World:
    def __init__(self, h) -> None:  # noqa: F811
        self.h, self.n = h, 0

    def sql(self, statement: str, **params):
        return self.h.sql(statement, **params)

    @property
    def engine(self):
        return self.h._engine

    def publisher(self, domain: str) -> uuid.UUID:
        return self.sql("INSERT INTO publishers (domain, name) VALUES (:d, :d) RETURNING id", d=domain)[0][0]

    def story(self, title: str, last_seen: datetime, first_seen: datetime | None = None) -> uuid.UUID:
        self.n += 1
        return self.sql(
            'INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt") VALUES (:s, :t, \'world\', :f, :l) RETURNING id',
            s=f"{title.lower().replace(' ', '-')}-{self.n}", t=title, f=first_seen or last_seen, l=last_seen,
        )[0][0]

    def article(self, publisher, title, mode="feed_excerpt", story=None, status=None, score=None, published=None, vector=None) -> uuid.UUID:
        self.n += 1
        article = self.sql(
            'INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "storyId", "storyAssignmentStatus", "storyAssignmentScore") '
            "VALUES (:p, :t, :u, :b, :m, :d, :s, :st, :sc) RETURNING id",
            p=publisher, t=title, u=f"https://{self.n}.example/story", b=None if mode == "metadata_only" else f"{title} body text", m=mode,
            d=published or datetime(2026, 8, 31, 9, tzinfo=UTC), s=story,
            st=(status or "auto_accepted") if story else None, sc=(1 if score is None else score) if story else None,
        )[0][0]
        if vector is not None:
            self.set_vector(article, vector)
        return article

    def set_vector(self, article, vector) -> None:
        self.sql('UPDATE articles SET embedding = CAST(:v AS vector) WHERE id = :i', v=to_vector_literal(vector), i=article)

    def centroid(self, story) -> list[float] | None:
        import json
        raw = self.sql('SELECT embedding::text FROM stories WHERE id = :i', i=story)[0][0]
        return None if raw is None else json.loads(raw)

    def row(self, table: str, id_, *columns: str):
        return self.sql(f'SELECT {", ".join(f"\"{c}\"" for c in columns)} FROM "{table}" WHERE id = :i', i=id_)[0]

    def cluster(self, embedder=None, namer=None, **deps):
        run = run_clustering(self.engine, ClusteringDeps(embedder or StubEmbedder(), namer or StubNamer(), **deps))
        assert run["assigned"] + run["heldForReview"] + run["seeded"] + run["unclustered"] == run["considered"], run
        return run


@pytest.fixture
def w(h):  # noqa: F811
    return World(h)


# --- the pass -------------------------------------------------------------------------------------------------------------

def test_embeds_every_eligible_article_in_batches_and_never_an_ineligible_one(w):
    p = w.publisher("one.example")
    for i in range(5):
        w.article(p, f"eligible {i}")
    metadata_only = w.article(p, "no text", mode="metadata_only")
    curated = w.article(p, "curated", mode="manual_fixture")
    embedder = StubEmbedder({"eligible": axis_vector(0)})
    run = w.cluster(embedder, embed_batch_size=2)
    assert embedder.requests == [2, 2, 1]
    assert run["embedded"] == 5
    assert w.sql("SELECT count(*) FROM articles WHERE embedding IS NOT NULL")[0][0] == 5
    for id_ in (metadata_only, curated):
        assert w.row("articles", id_, "embedding")[0] is None


def test_joins_the_nearest_live_story_above_the_threshold_and_widens_its_span(w):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    seen = hours_ago(5)
    story = w.story("Live event", seen)
    w.article(first, "the first report", story=story, vector=axis_vector(0), published=seen)
    published = hours_ago(1)
    joiner = w.article(second, "a closer match", vector=axis_vector(0, 0.1), published=published)
    run = w.cluster()
    assert (run["assigned"], run["heldForReview"], run["storiesCreated"], run["unclustered"]) == (1, 0, 0, 0)
    status, score, story_id = w.row("articles", joiner, "storyAssignmentStatus", "storyAssignmentScore", "storyId")
    assert (status, story_id) == ("auto_accepted", story)
    assert score == pytest.approx(math.cos(0.1), abs=1e-4)
    first_seen, last_seen = w.row("stories", story, "firstSeenAt", "lastSeenAt")
    assert (first_seen, last_seen) == (seen, published)
    centroid = w.centroid(story)
    assert centroid[0] == pytest.approx((1 + math.cos(0.1)) / 2, abs=1e-6)


def test_a_centroid_refreshed_by_one_candidate_scores_the_next_in_the_same_run(w):
    first, second, third = (w.publisher(f"{n}.example") for n in ("one", "two", "three"))
    story = w.story("Growing event", hours_ago(3))
    w.article(first, "member", story=story, vector=axis_vector(0), published=hours_ago(3))
    # 0.84 off-axis would be a proposal alone; the first joiner pulls the centroid towards it.
    a = w.article(second, "joiner a", vector=axis_vector(0, 0.3), published=hours_ago(2))
    b = w.article(third, "joiner b", vector=axis_vector(0, 0.35), published=hours_ago(1))
    run = w.cluster()
    assert run["assigned"] == 2
    assert {w.row("articles", id_, "storyId")[0] for id_ in (a, b)} == {story}


def test_a_dormant_story_is_refused_at_any_similarity_and_a_live_one_below_the_threshold(w):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    dormant = w.story("Dormant", hours_ago(24 * 20))
    w.article(first, "old member", story=dormant, vector=axis_vector(0), published=hours_ago(24 * 20))
    live = w.story("Live", hours_ago(2))
    w.article(first, "live member", story=live, vector=axis_vector(1), published=hours_ago(2))
    exact_but_dormant = w.article(second, "matches the dormant one exactly", vector=axis_vector(0))
    below = w.article(second, "far from the live one", vector=axis_vector(1, BELOW_REVIEW))
    run = w.cluster()
    assert (run["assigned"], run["heldForReview"], run["unclustered"]) == (0, 0, 2)
    assert [w.row("articles", id_, "storyId")[0] for id_ in (exact_but_dormant, below)] == [None, None]


def test_a_story_last_seen_five_days_ago_is_still_inside_the_one_week_window(w):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    story = w.story("Five days old", hours_ago(24 * 5))
    w.article(first, "member", story=story, vector=axis_vector(0), published=hours_ago(24 * 5))
    joiner = w.article(second, "match", vector=axis_vector(0))
    w.cluster()
    assert w.row("articles", joiner, "storyId")[0] == story


@pytest.mark.parametrize("threshold", [0, 0.6, 0.85, 1])
def test_the_shortlist_never_drops_a_pair_the_exact_score_accepts(monkeypatch, threshold):
    monkeypatch.setattr("tessera.clustering.run.MATCH_BLOCK", 7)  # smaller than the corpus, so blocks meet mid-list
    rng = random.Random(220)
    base = [rng.gauss(0, 1) for _ in range(16)]
    vectors = [[x + rng.gauss(0, spread) for x in base] for spread in (0, 0, 0.3, 0.6, 1, 3) for _ in range(5)]
    vectors += [[0.0] * 16, axis_vector(0)[:16], axis_vector(0, 0.15)[:16]]
    candidates = [make_candidate(uuid.uuid4(), "t", uuid.uuid4(), hours_ago(1), v) for v in vectors]

    shortlists = list(likely_matches(candidates, threshold))

    assert [seed for seed, _ in shortlists] == candidates
    for seed, others in shortlists:
        accepted = [c for c in candidates if cosine_similarity(seed, c) >= threshold]
        assert [c for c in others if cosine_similarity(seed, c) >= threshold] == accepted
        assert all(cosine_similarity(seed, c) >= threshold - 1e-6 for c in others)
    assert list(likely_matches([], threshold)) == []


def test_one_publisher_repeating_itself_never_seeds_a_story(w):
    p = w.publisher("only.example")
    a = w.article(p, "first take", vector=axis_vector(0), published=hours_ago(2))
    b = w.article(p, "second take", vector=axis_vector(0), published=hours_ago(1))
    run = w.cluster()
    assert (run["storiesCreated"], run["seeded"], run["unclustered"]) == (0, 0, 2)
    assert [w.row("articles", id_, "storyId")[0] for id_ in (a, b)] == [None, None]
    assert w.sql("SELECT count(*) FROM stories")[0][0] == 0


def test_seeds_a_story_from_two_corroborating_publishers_named_after_its_medoid(w):
    one, two, three = (w.publisher(f"{n}.example") for n in ("one", "two", "three"))
    early = w.article(one, "Regional talks reopen", vector=axis_vector(0, 0.2), published=hours_ago(5))
    medoid = w.article(two, "Regional ceasefire talks resume", vector=axis_vector(0), published=hours_ago(3))
    late = w.article(three, "Talks resume, mediators say", vector=axis_vector(0, -0.2), published=hours_ago(1))
    unrelated = w.article(one, "Cup final venue", vector=axis_vector(9))
    run = w.cluster()
    assert (run["storiesCreated"], run["seeded"], run["assigned"], run["unclustered"]) == (1, 3, 0, 1)
    story_id, title, slug, category, summary, first, last, run_id = w.sql(
        'SELECT id, title, slug, category, summary, "firstSeenAt", "lastSeenAt", "clusteringRunId" FROM stories')[0]
    assert (title, category, summary, run_id) == ("Regional ceasefire talks resume", DEFAULT_STORY_CATEGORY, None, run["id"])
    assert slug == f"regional-ceasefire-talks-resume-{str(medoid)[:8]}"
    assert (first, last) == (w.row("articles", early, "publishedAt")[0], w.row("articles", late, "publishedAt")[0])
    assert w.centroid(story_id) is not None
    assert w.sql('SELECT count(*) FROM articles WHERE "storyId" = :s', s=story_id)[0][0] == 3
    assert w.row("articles", unrelated, "storyId")[0] is None
    # Each member's score is its cosine to the medoid, written as a double.
    assert w.row("articles", medoid, "storyAssignmentScore")[0] == pytest.approx(1.0)


def test_a_symmetric_pair_picks_the_earlier_report_as_medoid_on_every_run(w):
    one, two = w.publisher("stable-one.example"), w.publisher("stable-two.example")
    for _ in range(2):  # fresh UUIDs each attempt: an id-keyed tie-break would not survive this
        w.sql("DELETE FROM articles")
        w.article(one, "Early report", vector=axis_vector(0), published=hours_ago(4))
        w.article(two, "Later report", vector=axis_vector(0), published=hours_ago(2))
        w.cluster()
        title, slug = w.sql("SELECT title, slug FROM stories")[0]
        assert title == "Early report" and "early-report" in slug
        w.sql("DELETE FROM stories")


def test_a_tied_medoid_falls_back_to_the_lower_title_by_utf16_code_unit(w):
    # U+FF5E (one UTF-16 unit, 0xFF5E) sorts before U+1F600 (surrogates 0xD83D..) by code point but after it by code unit.
    one, two = w.publisher("one.example"), w.publisher("two.example")
    same = hours_ago(2)
    w.article(one, "～ report", vector=axis_vector(0), published=same)
    w.article(two, "\U0001f600 report", vector=axis_vector(0), published=same)
    w.cluster()
    assert w.sql("SELECT title FROM stories")[0][0] == "\U0001f600 report"


def test_articles_that_do_not_all_match_each_other_are_not_one_new_story(w):
    one, two, three = (w.publisher(f"{n}.example") for n in ("one", "two", "three"))
    # a~b and b~c match, a~c does not: no group of three exists.
    a = w.article(one, "a", vector=axis_vector(0, 0.0), published=hours_ago(3))
    b = w.article(two, "b", vector=axis_vector(0, 0.45), published=hours_ago(2))
    c = w.article(three, "c", vector=axis_vector(0, 0.9), published=hours_ago(1))
    run = w.cluster()
    assert run["storiesCreated"] == 1 and run["seeded"] == 2
    placed = [w.row("articles", id_, "storyId")[0] for id_ in (a, b, c)]
    assert sum(story is not None for story in placed) == 2 and len(set(placed)) <= 2


def test_a_curated_story_has_a_centroid_but_no_live_article_ever_joins_it(w):
    one, two = w.publisher("one.example"), w.publisher("two.example")
    curated = w.story("Curated", hours_ago(1))
    w.article(one, "fixture", mode="manual_fixture", story=curated, vector=axis_vector(0), published=hours_ago(1))
    live = w.article(two, "a live exact match", vector=axis_vector(0))
    run = w.cluster()
    assert w.centroid(curated) is not None
    assert w.row("articles", live, "storyId")[0] is None
    assert (run["assigned"], run["heldForReview"], run["unclustered"]) == (0, 0, 1)
    assert w.sql('SELECT count(*) FROM articles WHERE "storyId" = :s', s=curated)[0][0] == 1


def test_a_manual_fixture_article_is_never_clustered_or_embedded(w):
    one = w.publisher("one.example")
    fixture = w.article(one, "fixture, no story")
    w.sql("UPDATE articles SET \"analysisTextMode\" = 'manual_fixture' WHERE id = :i", i=fixture)
    embedder = StubEmbedder()
    run = w.cluster(embedder)
    assert (run["embedded"], run["considered"], embedder.requests) == (0, 0, [])


def test_the_nearest_of_two_stories_wins_not_merely_one_above_the_threshold(w):
    one, two, three = (w.publisher(f"{n}.example") for n in ("one", "two", "three"))
    near, far = w.story("Near", hours_ago(2)), w.story("Far", hours_ago(2))
    w.article(one, "near member", story=near, vector=axis_vector(0, 0.05), published=hours_ago(2))
    w.article(two, "far member", story=far, vector=axis_vector(0, 0.4), published=hours_ago(2))
    joiner = w.article(three, "joiner", vector=axis_vector(0, 0.0))
    w.cluster()
    assert w.row("articles", joiner, "storyId")[0] == near


def test_a_story_loses_its_centroid_once_enrichment_has_cleared_its_members_vectors(w):
    one = w.publisher("one.example")
    story = w.story("Stale", hours_ago(2))
    member = w.article(one, "member", story=story, vector=axis_vector(0), published=hours_ago(2))
    w.cluster()
    assert w.centroid(story) == axis_vector(0)
    w.sql("UPDATE articles SET embedding = NULL WHERE id = :i", i=member)
    w.sql("UPDATE articles SET \"analysisTextMode\" = 'metadata_only' WHERE id = :i", i=member)  # nothing to re-embed from
    w.cluster()
    assert w.centroid(story) is None


def test_a_borderline_assignment_is_held_for_review_and_changes_nothing_about_the_story(w):
    one, two = w.publisher("one.example"), w.publisher("two.example")
    seen = hours_ago(3)
    story = w.story("Borderline event", seen)
    w.article(one, "the one report there is", story=story, vector=axis_vector(0), published=seen)
    updated_at = w.row("stories", story, "lastUpdatedAt")[0]
    off_axis = in_review_band(0.5)
    candidate = w.article(two, "possibly the same event", vector=axis_vector(0, off_axis), published=truncate_ms(datetime.now(UTC)))
    run = w.cluster()
    assert (run["considered"], run["assigned"], run["heldForReview"], run["unclustered"], run["storiesCreated"]) == (1, 0, 1, 0, 0)
    status, score, story_id = w.row("articles", candidate, "storyAssignmentStatus", "storyAssignmentScore", "storyId")
    assert (status, story_id) == ("pending_review", story)
    assert score == pytest.approx(math.cos(off_axis), abs=1e-4)
    # The span is what the recency gate reads and the centroid scores every later candidate: a guess moves neither, nor the clock.
    assert w.row("stories", story, "lastSeenAt")[0] == seen
    assert w.row("stories", story, "lastUpdatedAt")[0] == updated_at
    assert w.centroid(story) == axis_vector(0)


def test_a_pairing_an_admin_rejected_is_not_proposed_again_and_the_next_best_story_is_offered(w):
    one, two = w.publisher("one.example"), w.publisher("two.example")
    best, next_best = w.story("Best", hours_ago(2)), w.story("Next best", hours_ago(2))
    w.article(one, "best member", story=best, vector=axis_vector(0), published=hours_ago(2))
    w.article(one, "next member", story=next_best, vector=axis_vector(0, 0.5), published=hours_ago(2))
    candidate = w.article(two, "candidate", vector=axis_vector(0, in_review_band(0.5)))
    admin = w.h.add_user("user_a", role="admin")
    w.sql('INSERT INTO rejected_story_assignments ("articleId", "storyId", "rejectedByUserId") VALUES (:a, :s, :u)', a=candidate, s=best, u=admin)
    w.cluster()
    assert w.row("articles", candidate, "storyId")[0] != best


def test_a_proposal_whose_text_enrichment_replaced_is_voided_and_rescored_from_what_is_held_now(w):
    one, two = w.publisher("one.example"), w.publisher("two.example")
    story = w.story("Re-enriched", hours_ago(2))
    w.article(one, "member", story=story, vector=axis_vector(0), published=hours_ago(2))
    proposal = w.article(two, "enriched body", story=story, status="pending_review", score=0.8, vector=axis_vector(0, in_review_band(0.5)))
    w.sql("UPDATE articles SET embedding = NULL WHERE id = :i", i=proposal)  # what enrichment does when it writes new text
    embedder = StubEmbedder({"enriched body": axis_vector(0, 0.1)})
    run = w.cluster(embedder)
    assert (run["embedded"], run["assigned"]) == (1, 1)
    status, score, story_id = w.row("articles", proposal, "storyAssignmentStatus", "storyAssignmentScore", "storyId")
    assert (status, story_id) == ("auto_accepted", story) and score == pytest.approx(math.cos(0.1), abs=1e-4)


def test_a_run_that_could_not_embed_is_recorded_failed_with_the_reason(w):
    w.article(w.publisher("one.example"), "needs a vector")
    run = w.cluster(FailingEmbedder())
    assert run["status"] == "failed" and "429 rate limited" in run["errorSummary"] and run["completedAt"] is not None
    assert w.sql("SELECT status FROM clustering_runs") == [("failed",)]


def test_a_failed_pass_reaches_error_tracking_once(w, sentry_events):
    init_error_tracking(Settings(database_url="postgresql://unused", redis_url="redis://unused", sentry_dsn=SENTRY_STUB_DSN, _env_file=None))
    events = sentry_events()
    w.article(w.publisher("one.example"), "needs a vector")
    assert w.cluster(FailingEmbedder())["status"] == "failed"
    sentry_sdk.flush()
    assert len(events) == 1 and "429 rate limited" in str(events[0]["exception"])


def test_a_succeeded_run_row_carries_the_ledger_and_no_error(w):
    one, two = w.publisher("one.example"), w.publisher("two.example")
    w.article(one, "x", vector=axis_vector(0))
    w.article(two, "y", vector=axis_vector(0))
    run = w.cluster()
    assert (run["status"], run["errorSummary"]) == ("succeeded", None)
    assert [run[k] for k in ("embedded", "considered", "assigned", "heldForReview", "seeded", "unclustered", "storiesCreated")] == [0, 2, 0, 0, 2, 0, 1]


# --- naming ---------------------------------------------------------------------------------------------------------------

def seedable_trio(w, prefix: str, plane: int, start_hours: float = 1) -> str:
    titles = [f"{prefix} talks reopen", f"{prefix} ceasefire talks resume", f"{prefix} mediators confirm talks"]
    for index, (title, offset) in enumerate(zip(titles, (0.2, 0.0, -0.2))):
        w.article(w.publisher(f"{prefix}-{index}.example"), title, vector=axis_vector(plane, offset), published=hours_ago(start_hours + index))
    return titles[1]


def story_titles(w) -> list[str]:
    return [title for (title,) in w.sql("SELECT title FROM stories ORDER BY title")]


def test_names_a_new_story_with_one_call_from_its_members_headlines_alone(w):
    medoid_title = seedable_trio(w, "regional", 0)
    namer = StubNamer([naming("Ceasefire talks resume in the region", "politics")])
    run = w.cluster(namer=namer)
    assert (run["status"], run["storiesCreated"], len(namer.requests)) == ("succeeded", 1, 1)
    request = namer.requests[0]
    assert (request.task, request.json, request.timeout_ms) == ("story_name", True, STORY_NAMING_TIMEOUT_MS)
    assert f"- {medoid_title}" in request.prompt and "- regional talks reopen" in request.prompt and "body text" not in request.prompt
    assert request.prompt.splitlines()[0] == "These headlines all report the same event:"
    title, category, slug = w.sql("SELECT title, category, slug FROM stories")[0]
    assert (title, category) == ("Ceasefire talks resume in the region", "politics")
    assert slug.startswith("ceasefire-talks-resume-in-the-region-")


def test_one_call_per_new_story_and_none_for_a_story_that_already_exists(w):
    existing = w.story("Existing coverage", hours_ago(2))
    w.article(w.publisher("member.example"), "existing member", story=existing, vector=axis_vector(5), published=hours_ago(2))
    w.article(w.publisher("joiner.example"), "joins the existing coverage", vector=axis_vector(5, 0.1), published=hours_ago(1))
    seedable_trio(w, "alpha", 0, 2)
    seedable_trio(w, "beta", 1, 6)
    namer = StubNamer([naming("Alpha named", "world"), naming("Beta named", "business")])
    run = w.cluster(namer=namer)
    assert (run["assigned"], run["storiesCreated"], len(namer.requests)) == (1, 2, 2)
    assert story_titles(w) == ["Alpha named", "Beta named", "Existing coverage"]


def test_the_medoid_name_is_kept_when_the_answer_is_not_an_exact_vocabulary_value(w):
    medoid_title = seedable_trio(w, "regional", 0)
    run = w.cluster(namer=StubNamer([naming("A perfectly good title", "POLITICS")]))
    assert (run["status"], run["storiesCreated"]) == ("succeeded", 1)
    assert w.sql("SELECT title, category FROM stories")[0] == (medoid_title, DEFAULT_STORY_CATEGORY)  # refused whole, not repaired


def test_the_medoid_name_is_kept_when_the_call_fails_or_answers_with_prose(w):
    first = seedable_trio(w, "alpha", 0, 1)
    second = seedable_trio(w, "beta", 1, 5)
    run = w.cluster(namer=StubNamer(["Sure! Here are some ideas for a title."]))  # the second call has no answer: it throws
    assert (run["status"], run["errorSummary"], run["storiesCreated"], run["seeded"]) == ("succeeded", None, 2, 6)
    assert story_titles(w) == sorted([first, second])


@pytest.mark.parametrize("answer", [
    naming("  spaced \n\t out  ", "world"),
    "```json\n" + naming("Fenced answer", "world") + "\n```",
    "<think>hmm</think>" + naming("After thinking", "world"),
])
def test_a_tolerable_answer_is_normalised_and_used(w, answer):
    seedable_trio(w, "regional", 0)
    w.cluster(namer=StubNamer([answer]))
    assert w.sql("SELECT title FROM stories")[0][0] in {"spaced out", "Fenced answer", "After thinking"}


def test_a_title_longer_than_120_utf16_units_is_refused(w):
    medoid_title = seedable_trio(w, "regional", 0)
    w.cluster(namer=StubNamer([naming("\U0001f600" * 61, "world")]))  # 122 code units, 61 code points
    assert w.sql("SELECT title FROM stories")[0][0] == medoid_title


def test_is_named_by_the_deterministic_mock_when_no_key_is_configured(w):
    medoid_title = seedable_trio(w, "regional", 0)
    w.cluster(namer=MockSynthesisProvider())
    assert w.sql("SELECT title FROM stories")[0][0] == f"[mock] {medoid_title}"


# --- the review queue -----------------------------------------------------------------------------------------------------

@pytest.fixture
def admin(h):  # noqa: F811
    for sub, role in (("user_s", "student"), ("user_i", "investor"), ("user_a", "admin")):
        h.add_user(sub, role=role)
    return h


def call(h, method, path, sub="user_a", **kw):  # noqa: F811
    return h.client.request(method, API + path, headers=h.headers(sub) if sub else {}, **kw)


def seed_proposal(w, score=0.8):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    story = w.story("Grid interconnector delayed", hours_ago(4))
    member = w.article(first, "Interconnector slips to 2029", story=story, vector=axis_vector(0), published=hours_ago(4))
    article = w.article(second, "Grid operator revises connection timetable", story=story, status="pending_review", score=score,
                        vector=axis_vector(0, in_review_band(0.5)), published=hours_ago(1))
    w.cluster()  # settles the Story's centroid, as a real pass would have; the proposal stays a proposal
    return story, article, member


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/clustering/pending", None),
    ("PATCH", "/clustering/pending/00000000-0000-4000-8000-000000000000", {"decision": "accept"}),
    ("POST", "/clustering/runs", None),
    ("POST", "/clustering/merges", {}),
    ("POST", "/clustering/merges/00000000-0000-4000-8000-000000000000/unmerge", None),
])
def test_every_handler_is_admin_only(admin, w, method, path, body):
    kw = {} if body is None else {"json": body}
    assert call(admin, method, path, sub=None, **kw).status_code == 401
    assert [call(admin, method, path, sub=sub, **kw).status_code for sub in ("user_s", "user_i")] == [403, 403]


def test_the_queue_lists_each_proposal_with_the_article_the_story_and_the_score(admin, w):
    story, article, _ = seed_proposal(w, 0.81)
    res = call(admin, "GET", "/clustering/pending")
    assert res.status_code == 200 and res.json()["total"] == 1 and len(res.json()["items"]) == 1
    item = res.json()["items"][0]
    assert list(item) == ["id", "title", "url", "publishedAt", "analysisTextMode", "publisher", "score", "proposedStory"]
    assert (item["id"], item["score"], item["publisher"]["domain"]) == (str(article), 0.81, "two.example")
    assert list(item["proposedStory"]) == ["id", "slug", "title", "category"] and item["proposedStory"]["id"] == str(story)


def test_an_empty_queue_is_an_empty_page_and_a_bad_sort_is_422(admin):
    assert call(admin, "GET", "/clustering/pending").json() == {"items": [], "page": 1, "pageSize": 20, "total": 0, "totalPages": 1}
    res = call(admin, "GET", "/clustering/pending?sort=title")
    assert (res.status_code, res.json()) == (422, {"error": "sort field must be one of: storyAssignmentScore, publishedAt"})


def test_the_queue_sorts_by_score_descending_by_default(admin, w):
    story, first_article, _ = seed_proposal(w, 0.78)
    higher = w.article(w.publisher("three.example"), "another", story=story, status="pending_review", score=0.83, vector=axis_vector(0, 0.5))
    assert [i["id"] for i in call(admin, "GET", "/clustering/pending").json()["items"]] == [str(higher), str(first_article)]
    assert [i["id"] for i in call(admin, "GET", "/clustering/pending?sort=storyAssignmentScore:asc").json()["items"]] == [str(first_article), str(higher)]


def test_accepting_a_proposal_makes_it_a_full_member_and_moves_the_story_with_it(admin, w):
    story, article, member = seed_proposal(w)
    before_clock = w.row("stories", story, "lastUpdatedAt")[0]
    res = call(admin, "PATCH", f"/clustering/pending/{article}", json={"decision": "accept"})
    assert (res.status_code, res.json()) == (200, {"articleId": str(article), "storyId": str(story), "decision": "accept"})
    status, score = w.row("articles", article, "storyAssignmentStatus", "storyAssignmentScore")
    assert (status, score) == ("auto_accepted", 0.8)  # the score stays as the run wrote it
    assert w.row("stories", story, "lastSeenAt")[0] == w.row("articles", article, "publishedAt")[0]
    assert w.row("stories", story, "lastUpdatedAt")[0] > before_clock
    centroid = w.centroid(story)
    assert centroid[0] == pytest.approx((1 + math.cos(in_review_band(0.5))) / 2, abs=1e-6)
    assert call(admin, "PATCH", f"/clustering/pending/{article}", json={"decision": "accept"}).status_code == 404  # already decided


def test_rejecting_a_proposal_leaves_it_unclustered_and_remembers_the_refusal(admin, w):
    story, article, _ = seed_proposal(w)
    admin_id = w.sql("SELECT id FROM users WHERE role = 'admin'")[0][0]
    res = call(admin, "PATCH", f"/clustering/pending/{str(article).upper()}", json={"decision": "reject"})
    assert res.status_code == 200 and res.json() == {"articleId": str(article).upper(), "storyId": str(story), "decision": "reject"}
    assert w.row("articles", article, "storyId", "storyAssignmentStatus", "storyAssignmentScore") == (None, None, None)
    assert w.sql('SELECT "articleId", "storyId", "rejectedByUserId" FROM rejected_story_assignments') == [(article, story, admin_id)]
    assert w.centroid(story) == axis_vector(0)  # a refusal moves nothing


@pytest.mark.parametrize(("path", "body", "status", "error"), [
    ("/clustering/pending/{pending}", {"decision": "maybe"}, 422, "decision must be one of: accept, reject"),
    ("/clustering/pending/{pending}", {}, 422, "decision must be one of: accept, reject"),
    ("/clustering/pending/not-a-uuid", {"decision": "maybe"}, 422, "decision must be one of: accept, reject"),
    ("/clustering/pending/not-a-uuid", {"decision": "accept"}, 404, "Pending assignment not found"),
    ("/clustering/pending/00000000-0000-4000-8000-000000000000", {"decision": "reject"}, 404, "Pending assignment not found"),
    ("/clustering/pending/{member}", {"decision": "accept"}, 404, "Pending assignment not found"),  # accepted, never pending
])
def test_a_decision_it_cannot_act_on_is_refused_rather_than_invented(admin, w, path, body, status, error):
    _, pending, member = seed_proposal(w)
    res = call(admin, "PATCH", path.format(pending=pending, member=member), json=body)
    assert (res.status_code, res.json()) == (status, {"error": error})
    assert w.row("articles", pending, "storyAssignmentStatus")[0] == "pending_review"


def test_a_non_object_body_is_a_missing_decision(admin, w):
    _, pending, _ = seed_proposal(w)
    for body in ([], None):
        res = call(admin, "PATCH", f"/clustering/pending/{pending}", json=body)
        assert (res.status_code, res.json()) == (422, {"error": "decision must be one of: accept, reject"})


def test_the_trigger_accepts_and_enqueues_and_a_second_press_adds_no_run(admin, h):  # noqa: F811
    import redis as redis_lib
    from tessera.celery_app import CLUSTERING_QUEUE
    r = redis_lib.Redis.from_url(h.client.app.state.settings.redis_url)
    assert call(admin, "POST", "/clustering/runs").status_code == 202
    assert call(admin, "POST", "/clustering/runs").json() == {"status": "accepted"}
    assert r.llen(CLUSTERING_QUEUE) == 1
    assert h.sql("SELECT count(*) FROM clustering_runs")[0][0] == 0  # the request clusters nothing: a pass is the worker's


# --- merge and unmerge ----------------------------------------------------------------------------------------------------

def seed_pair(w):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    # Spans equal their accepted members', as a real Story's does, so a before/after diff shows only what a merge cycle changes.
    survivor, merged = w.story("Refinery outage", hours_ago(8), hours_ago(10)), w.story("Refinery fire", hours_ago(3), hours_ago(6))
    kept = [
        w.article(first, "Outage cuts refinery output", story=survivor, vector=axis_vector(0), published=hours_ago(10)),
        w.article(second, "Refining output down after outage", story=survivor, vector=axis_vector(0), published=hours_ago(8)),
    ]
    moved = [
        w.article(first, "Fire at the refinery", story=merged, vector=axis_vector(1), published=hours_ago(6)),
        w.article(second, "Blaze halts refining", story=merged, vector=axis_vector(1), published=hours_ago(3)),
    ]
    proposal = w.article(second, "Fuel prices tick up", story=merged, status="pending_review", score=0.79, vector=axis_vector(5), published=hours_ago(1))
    w.cluster()  # settles both centroids, as a real pass would have
    return survivor, merged, kept, moved, proposal


def merge(admin, survivor, merged, sub="user_a"):
    return call(admin, "POST", "/clustering/merges", sub=sub, json={"survivorStoryId": str(survivor), "mergedStoryId": str(merged)})


def test_a_merge_moves_every_article_recomputes_the_survivor_and_deletes_the_emptied_story(admin, w):
    survivor, merged, kept, moved, proposal = seed_pair(w)
    res = merge(admin, survivor, merged)
    assert (res.status_code, res.json()) == (200, {"survivorStoryId": str(survivor), "mergedStoryId": str(merged), "movedArticles": 3})
    for id_ in (*moved, proposal):
        assert w.row("articles", id_, "storyId")[0] == survivor
    assert w.row("articles", proposal, "storyAssignmentStatus")[0] == "pending_review"  # a correction to Stories, not a decision
    centroid = w.centroid(survivor)  # two accepted members on each of two planes: the proposal counts for neither mean nor span
    assert (centroid[0], centroid[2], centroid[10]) == pytest.approx((0.5, 0.5, 0), abs=1e-6)
    first, last = w.row("stories", survivor, "firstSeenAt", "lastSeenAt")
    assert (first, last) == (w.row("articles", kept[0], "publishedAt")[0], w.row("articles", moved[1], "publishedAt")[0])
    assert w.sql("SELECT count(*) FROM stories WHERE id = :i", i=merged)[0][0] == 0  # deleted, not tombstoned
    assert w.sql("SELECT count(*) FROM articles")[0][0] == 5  # and it took no Articles with it
    record = w.sql('SELECT "survivorStoryId", "mergedStoryId", "mergedStory", "articles" FROM story_merge_records')
    assert len(record) == 1 and record[0][2]["id"] == str(merged) and len(record[0][3]) == 3


def test_a_moved_proposal_is_rescored_against_the_survivor_and_one_it_cannot_score_is_unscored(admin, w):
    survivor, merged, _, _, proposal = seed_pair(w)
    merge(admin, survivor, merged)
    score = w.row("articles", proposal, "storyAssignmentScore")[0]
    assert score == pytest.approx(0.0, abs=1e-6)  # axis_vector(5) is orthogonal to the merged mean
    survivor2, merged2 = w.story("A", hours_ago(2)), w.story("B", hours_ago(2))
    w.article(w.publisher("y.example"), "m", story=merged2, vector=axis_vector(2), published=hours_ago(2))
    w.article(w.publisher("q.example"), "s", story=survivor2, vector=axis_vector(2), published=hours_ago(2))
    w.cluster()
    # Enrichment cleared this proposal's vector after the run: nothing to compare, so no number about a deleted Story.
    lost = w.article(w.publisher("z.example"), "lost vector", story=merged2, status="pending_review", score=0.9, published=hours_ago(2))
    merge(admin, survivor2, merged2)
    assert w.row("articles", lost, "storyAssignmentScore")[0] is None and w.row("articles", lost, "storyAssignmentStatus")[0] == "pending_review"


@pytest.mark.parametrize(("body", "status", "error"), [
    ({}, 422, "survivorStoryId and mergedStoryId must both be Story ids"),
    ({"survivorStoryId": "x", "mergedStoryId": "y"}, 422, "survivorStoryId and mergedStoryId must both be Story ids"),
    ({"survivorStoryId": 1, "mergedStoryId": "00000000-0000-4000-8000-000000000000"}, 422, "survivorStoryId and mergedStoryId must both be Story ids"),
    ({"survivorStoryId": "00000000-0000-4000-8000-000000000000", "mergedStoryId": "00000000-0000-4000-8000-000000000000"}, 422, "A Story cannot be merged into itself"),
    ({"survivorStoryId": "00000000-0000-4000-8000-000000000000", "mergedStoryId": "00000000-0000-4000-8000-000000000001"}, 404, "Story not found"),
])
def test_a_merge_that_would_not_be_a_correction_is_refused(admin, body, status, error):
    res = call(admin, "POST", "/clustering/merges", json=body)
    assert (res.status_code, res.json()) == (status, {"error": error})


def test_one_id_in_two_cases_is_not_the_same_story_to_the_reference_it_is_a_missing_pair(admin, w):
    survivor, _, _, _, _ = seed_pair(w)
    res = call(admin, "POST", "/clustering/merges", json={"survivorStoryId": str(survivor), "mergedStoryId": str(survivor).upper()})
    assert (res.status_code, res.json()) == (404, {"error": "Story not found"})
    assert w.sql("SELECT count(*) FROM articles WHERE \"storyId\" = :s", s=survivor)[0][0] == 2


def test_a_merge_into_or_out_of_the_curated_corpus_is_refused_and_changes_nothing(admin, w):
    one = w.publisher("one.example")
    curated, live = w.story("Curated", hours_ago(1)), w.story("Live", hours_ago(1))
    w.article(one, "fixture", mode="manual_fixture", story=curated, published=hours_ago(1))
    w.article(one, "live", story=live, published=hours_ago(1))
    for survivor, merged in ((live, curated), (curated, live)):
        res = merge(admin, survivor, merged)
        assert (res.status_code, res.json()) == (422, {"error": "A Story in the Curated Corpus cannot be merged"})
    assert w.sql("SELECT count(*) FROM stories")[0][0] == 2 and w.sql("SELECT count(*) FROM story_merge_records")[0][0] == 0


def plant_citations(w, merged, admin_id):
    """What a merge repoints and an unmerge restores: an EvidenceSet, a GenerationRun and a Brief on the emptied Story, and a refusal."""
    evidence = w.sql(
        'INSERT INTO evidence_sets ("storyId", "contentHash", "articleCount", "distinctPublisherCount") VALUES (:s, \'h\', 1, 1) RETURNING id', s=merged)[0][0]
    run = w.sql(
        'INSERT INTO generation_runs ("storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt") '
        "VALUES (:s, :e, 'student_context', 'v1', 'completed', 'mock', 'mock', now(), now()) RETURNING id", s=merged, e=evidence)[0][0]
    brief = w.sql(
        'INSERT INTO intelligence_briefs (title, category, "ownerId", "storyId", "generationRunId") VALUES (\'A brief\', \'world\', :o, :s, :r) RETURNING id',
        o=admin_id, s=merged, r=run)[0][0]
    return evidence, run, brief


def table_state(w, tables):
    """Every column of every row, for a before/after diff."""
    return {t: sorted(map(repr, w.sql(f'SELECT * FROM "{t}"'))) for t in tables}


def test_unmerge_restores_what_the_merge_changed_and_repoints_what_cites_the_stories(admin, w):
    survivor, merged, kept, moved, proposal = seed_pair(w)
    admin_id = w.sql("SELECT id FROM users WHERE role = 'admin'")[0][0]
    evidence, run, brief = plant_citations(w, merged, admin_id)
    w.sql('INSERT INTO rejected_story_assignments ("articleId", "storyId", "rejectedByUserId", "rejectedAt") VALUES (:a, :s, :u, :t)',
          a=kept[0], s=merged, u=admin_id, t=datetime(2026, 8, 30, 12, tzinfo=UTC))
    before = table_state(w, ["articles", "rejected_story_assignments", "evidence_sets", "generation_runs", "intelligence_briefs"])
    story_before = {r[0]: r for r in w.sql('SELECT id, slug, title, summary, category, "firstSeenAt", "lastSeenAt", "clusteringRunId", embedding::text FROM stories')}

    assert merge(admin, survivor, merged).status_code == 200
    for table, id_ in (("evidence_sets", evidence), ("generation_runs", run), ("intelligence_briefs", brief)):
        assert w.row(table, id_, "storyId")[0] == survivor  # a Brief and its analysis outlive the Story they were made on
    assert w.sql('SELECT "evidenceSetIds", "generationRunIds", "briefIds" FROM story_merge_records') == [([evidence], [run], [brief])]

    merge_id = w.sql("SELECT id FROM story_merge_records")[0][0]
    res = call(admin, "POST", f"/clustering/merges/{merge_id}/unmerge")
    assert (res.status_code, res.json()) == (200, {"status": "unmerged", "survivorStoryId": str(survivor), "restoredStoryId": str(merged), "restoredArticles": 3})
    assert table_state(w, list(before)) == before  # every Article, decision, score, citation and refusal exactly as it was
    story_after = {r[0]: r for r in w.sql('SELECT id, slug, title, summary, category, "firstSeenAt", "lastSeenAt", "clusteringRunId", embedding::text FROM stories')}
    # What the reference's unmerge leaves behind (discrepancy D91): the survivor's span stays widened to the merged members' (and the
    # clocks `createdAt`/`lastUpdatedAt` are fresh, and not selected here). Everything else is back to the byte.
    assert story_after[survivor][6] == w.row("articles", moved[1], "publishedAt")[0] and story_before[survivor][6] != story_after[survivor][6]
    story_after[survivor] = story_before[survivor]
    assert story_after == story_before
    assert w.sql("SELECT count(*) FROM story_merge_records")[0][0] == 0
    assert call(admin, "POST", f"/clustering/merges/{merge_id}/unmerge").status_code == 404


def test_an_unmerge_is_refused_once_a_moved_article_has_left_the_survivor(admin, w):
    survivor, merged, _, moved, _ = seed_pair(w)
    merge(admin, survivor, merged)
    other = w.story("Elsewhere", hours_ago(1))
    w.sql('UPDATE articles SET "storyId" = :s WHERE id = :i', s=other, i=moved[0])
    merge_id = w.sql("SELECT id FROM story_merge_records")[0][0]
    res = call(admin, "POST", f"/clustering/merges/{merge_id}/unmerge")
    assert (res.status_code, res.json()) == (422, {"error": "This Story merge can no longer be reversed"})
    assert w.sql("SELECT count(*) FROM story_merge_records")[0][0] == 1
    assert call(admin, "POST", "/clustering/merges/not-a-uuid/unmerge").json() == {"error": "Story merge not found"}


def test_merge_snapshots_are_written_in_the_references_json_forms(admin, w):
    survivor, merged, _, moved, _ = seed_pair(w)
    w.sql('UPDATE articles SET "storyAssignmentScore" = 1 WHERE id = :i', i=moved[0])
    merge(admin, survivor, merged)
    stored = w.sql("SELECT articles::text, \"mergedStory\"::text FROM story_merge_records")[0]
    assert '"storyAssignmentScore": 1,' in stored[0] or '"storyAssignmentScore": 1}' in stored[0]  # `1`, as JSON.stringify writes it, not `1.0`
    assert '"firstSeenAt": "' in stored[1] and stored[1].count("Z\"") >= 2  # dates are ISO strings with milliseconds, as `toJSON` writes them


def test_the_mock_embedder_still_clusters_a_pair_of_identical_texts(w):
    """Identical Mock text gives identical vectors (cosine 1): the one route by which a Mock-embedded corpus ever matches."""
    one, two = w.publisher("one.example"), w.publisher("two.example")
    a, b = w.article(one, "same words"), w.article(two, "same words")
    run = w.cluster(MockEmbeddingProvider())
    assert (run["embedded"], run["storiesCreated"], run["seeded"]) == (2, 1, 2)
    assert w.row("articles", a, "storyId")[0] == w.row("articles", b, "storyId")[0]
