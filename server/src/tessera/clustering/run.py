"""Port of `runClustering` in `backend/src/clustering/runClustering.ts` (ADR-0026): embed, centroid, nearest Story, one ClusteringRun row.

Newly eligible Articles are embedded, every Story's centroid is recomputed from its accepted members, and each Unclustered Article
is scored against the nearest live Story. At or above the similarity threshold it joins; in the band beneath it, it is held as a
proposal for an Admin; below both it stays Unclustered. What matches no Story may seed a new one, but only with a second Article
from a different Publisher (no singleton Stories). The Curated Corpus is closed to the pass in both directions (ADR-0029).
Last, each new Story may join the Thread of an earlier one (`threads.py`, ADR-0047), which changes nothing the pass did before.

Centroids are never computed here: they are pgvector's `avg` over accepted members (`accepted_centroid_sql`), the same expression
the reference runs, so stored centroids are equal rather than merely close. The pairwise scores the reference computes in
JavaScript doubles are computed here the same way, left to right over each vector (never `sum()`, which compensates since 3.12).
numpy only shortlists the pairs worth that exact score.
"""

import json
import logging
import math
import uuid
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import sentry_sdk
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from tessera.clustering.config import DEFAULT_STORY_CATEGORY, review_threshold
from tessera.clustering.naming import name_new_story, story_slug
from tessera.clustering.threads import join_threads
from tessera.embeddings import EmbeddingProvider, embedding_model_id, embedding_text, to_vector_literal
from tessera.generation.comparable import invalidate_comparable_stories_cache
from tessera.generation.evidence import truncate_ms
from tessera.lib.cache import Cache
from tessera.lib.story_membership import ACCEPTED_ASSIGNMENT, PENDING_ASSIGNMENT, accepted_centroid_set_sql, accepted_centroid_sql
from tessera.lib.text_modes import CLUSTERABLE_TEXT_MODES
from tessera.synthesis import SynthesisProvider

log = logging.getLogger("tessera.clustering")

# Seeds scored per matrix product, so the scores never sit in memory as one candidates-by-candidates matrix.
MATCH_BLOCK = 256


@dataclass
class ClusteringDeps:
    embedder: EmbeddingProvider
    namer: SynthesisProvider
    # Every pass hands the Story reads their cache back; None skips it (a test without Redis).
    cache: Cache | None = None
    similarity_threshold: float = 0.85
    recency_window_hours: float = 168
    embed_batch_size: float = 32


@dataclass(eq=False)
class Candidate:
    id: uuid.UUID
    title: str
    publisherId: uuid.UUID
    publishedAt: datetime
    vector: array[float]
    norm: float  # sum of squares, accumulated left to right: the same number `cosineSimilarity` recomputes on every call


@dataclass
class NearestStory:
    id: uuid.UUID
    similarity: float
    vector: array[float]


def sum_of_squares(vector: array[float]) -> float:
    total = 0.0
    for x in vector:
        total += x * x
    return total


def cosine_similarity(a: Candidate, b: Candidate) -> float:
    dot = 0.0
    for x, y in zip(a.vector, b.vector):  # not sum(): Python 3.12+ compensates and would round differently from `dot += x * y`
        dot += x * y
    if a.norm == 0 or b.norm == 0:
        return 0
    return dot / math.sqrt(a.norm * b.norm)


def make_candidate(row_id: uuid.UUID, title: str, publisher_id: uuid.UUID, published_at: datetime, vector: array[float]) -> Candidate:
    return Candidate(row_id, title, publisher_id, truncate_ms(published_at), vector, sum_of_squares(vector))


def parse_vector(literal: str) -> array[float]:
    """Doubles in one block, a quarter of the memory of a list of Python floats and the same numbers when read back."""
    return array("d", json.loads(literal))


def _ms(moment: datetime) -> int:
    return (moment - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def _utf16(value: str) -> bytes:
    """JavaScript compares strings by UTF-16 code unit; Python by code point. They differ for characters above U+FFFF."""
    return value.encode("utf-16-be", "surrogatepass")


def outcome_for(similarity: float, threshold: float) -> str | None:
    """ADR-0026's band, read top down: above the threshold membership is a fact, in the band beneath it a proposal for an Admin,
    below both nothing at all (the Article stays Unclustered and is reconsidered next run)."""
    if similarity >= threshold:
        return ACCEPTED_ASSIGNMENT
    if similarity >= review_threshold(threshold):
        return PENDING_ASSIGNMENT
    return None


def void_proposals_awaiting_re_embedding(engine: Engine) -> None:
    """#50: a proposal is a judgement about the text that scored it. Enrichment nulls the vector when it writes new text, so a
    pending assignment on a null-vector Article describes text Tessera no longer holds. Void it, and this same run rescores the
    Article from what it holds now (candidates are Articles with no storyId, so a re-enriched proposal would otherwise sit in the
    review queue forever, showing a reviewer a score for a body that has been replaced)."""
    with engine.begin() as conn:
        conn.execute(
            text('UPDATE "articles" SET "storyId" = NULL, "storyAssignmentStatus" = NULL, "storyAssignmentScore" = NULL '
                 'WHERE "storyAssignmentStatus" = :pending AND "embedding" IS NULL'),
            {"pending": PENDING_ASSIGNMENT},
        )


def embed_eligible_articles(engine: Engine, embedder: EmbeddingProvider, batch_size: float) -> int:
    """ADR-0026: a null vector means needs embedding. Drains the whole eligible backlog each run, in bounded provider requests."""
    with engine.connect() as conn:
        pending = conn.execute(
            text('SELECT "id", "title", "analysisText", "analysisTextMode" FROM "articles" '
                 'WHERE "embedding" IS NULL AND "analysisTextMode" = ANY(CAST(:modes AS varchar[])) ORDER BY "publishedAt" DESC'),
            {"modes": CLUSTERABLE_TEXT_MODES},
        ).all()
    model = embedding_model_id(embedder)
    embedded = 0
    start = 0.0
    while start < len(pending):
        batch = pending[math.trunc(start): math.trunc(start + batch_size)]  # `slice` truncates its bounds
        vectors = embedder.embed_batch([embedding_text(row.title, row.analysisText) for row in batch], "passage")
        for row, vector in zip(batch, vectors):
            with engine.begin() as conn:
                result = conn.execute(
                    text('UPDATE "articles" SET "embedding" = CAST(:vector AS vector), "embeddingModel" = :model '
                         'WHERE "id" = :id AND "embedding" IS NULL AND "analysisTextMode" = :mode'),
                    {"vector": to_vector_literal(vector), "model": model, "id": row.id, "mode": row.analysisTextMode},
                )
                embedded += result.rowcount
        start += batch_size
    return embedded


def recompute_story_centroids(engine: Engine) -> None:
    """Every Story, curated ones included: a Story whose members all lost their vectors must also lose its stale centroid. Accepted
    members only (#50): a pending assignment carries this Story's id but is a proposal about it, and letting one into the mean would
    let a borderline guess move the centroid that scores the next candidate."""
    with engine.begin() as conn:
        conn.execute(text(f'UPDATE "stories" s SET {accepted_centroid_set_sql("s")}'))


def load_candidates(engine: Engine) -> list[Candidate]:
    with engine.connect() as conn:
        rows = conn.execution_options(yield_per=500).execute(  # in batches: a vector's text is larger than its doubles
            text('SELECT "id", "title", "publisherId", "publishedAt", "embedding"::text AS vector FROM "articles" '
                 'WHERE "storyId" IS NULL AND "embedding" IS NOT NULL AND "analysisTextMode" = ANY(CAST(:modes AS varchar[])) '
                 'ORDER BY "publishedAt" DESC, "id" ASC'),
            {"modes": CLUSTERABLE_TEXT_MODES},
        )
        return [make_candidate(r.id, r.title, r.publisherId, r.publishedAt, parse_vector(r.vector)) for r in rows]


def curated_story_ids(engine: Engine) -> list[uuid.UUID]:
    with engine.connect() as conn:
        return [r.storyId for r in conn.execute(
            text('SELECT DISTINCT "storyId" FROM "articles" WHERE "analysisTextMode" = \'manual_fixture\' AND "storyId" IS NOT NULL')
        )]


def rejected_stories_by_article(engine: Engine) -> dict[uuid.UUID, list[uuid.UUID]]:
    """#50: a pairing an Admin has rejected is not a candidate again. Read once for the whole run: the table holds one row per human
    decision, so it is the smallest thing this job loads."""
    by_article: dict[uuid.UUID, list[uuid.UUID]] = {}
    with engine.connect() as conn:
        for row in conn.execute(text('SELECT "articleId", "storyId" FROM "rejected_story_assignments"')):
            by_article.setdefault(row.articleId, []).append(row.storyId)
    return by_article


def nearest_story(engine: Engine, vector: array[float], seen_since: datetime, excluded: list[uuid.UUID]) -> NearestStory | None:
    with engine.connect() as conn:
        row = conn.execute(
            text('SELECT "id", 1 - ("embedding" <=> CAST(:vector AS vector)) AS similarity, "embedding"::text AS vector FROM "stories" '
                 'WHERE "embedding" IS NOT NULL AND "lastSeenAt" >= :seen_since AND NOT ("id" = ANY(CAST(:excluded AS uuid[]))) '
                 'ORDER BY "embedding" <=> CAST(:vector AS vector) LIMIT 1'),
            {"vector": to_vector_literal(vector), "seen_since": seen_since, "excluded": excluded},
        ).first()
    return None if row is None else NearestStory(row.id, float(row.similarity), parse_vector(row.vector))


def assign_to_story(engine: Engine, candidate: Candidate, story: NearestStory, status: str) -> bool:
    """The clustering pass's writer of a Story Assignment onto an existing Story, for both outcomes the band produces: an accepted
    assignment, which grows the Story, and a proposal held for review, which does not touch it at all (#50). Review
    (`review.py`), Story merge (`merge.py`) and Enrichment (`run_connector`) write assignments too, each under its own locks."""
    with engine.begin() as conn:
        # Lock and revalidate the exact vectors used for scoring. Enrichment may run beside clustering and NULL a vector after
        # candidates and centroids were read; membership must never commit from that stale snapshot.
        if conn.execute(
            text('SELECT "id" FROM "articles" WHERE "id" = :id AND "storyId" IS NULL AND "embedding" = CAST(:vector AS vector) FOR UPDATE'),
            {"id": candidate.id, "vector": to_vector_literal(candidate.vector)},
        ).first() is None:
            return False

        # Lock members before comparing the stored centroid with their current mean, so enrichment cannot invalidate it between
        # validation and assignment.
        conn.execute(text('SELECT "id" FROM "articles" WHERE "storyId" = :story ORDER BY "id" FOR UPDATE'), {"story": story.id}).all()
        if conn.execute(
            text(f'SELECT s."id" FROM "stories" s WHERE s."id" = :story AND s."embedding" = CAST(:vector AS vector) '
                 f'AND s."embedding" = {accepted_centroid_sql("s")} FOR UPDATE'),
            {"story": story.id, "vector": to_vector_literal(story.vector)},
        ).first() is None:
            return False

        conn.execute(
            text('UPDATE "articles" SET "storyId" = :story, "storyAssignmentStatus" = :status, "storyAssignmentScore" = :score WHERE "id" = :id'),
            {"story": story.id, "status": status, "score": story.similarity, "id": candidate.id},
        )
        # A proposal changes nothing about the Story: not its centroid, and not its span, which is what the recency gate reads, so a
        # borderline guess must not be able to keep a dormant Story alive for the next run.
        if status != ACCEPTED_ASSIGNMENT:
            return True
        conn.execute(
            text('UPDATE "stories" s SET "firstSeenAt" = LEAST(s."firstSeenAt", :published), "lastSeenAt" = GREATEST(s."lastSeenAt", :published), '
                 f'{accepted_centroid_set_sql("s")}, "lastUpdatedAt" = now() WHERE s."id" = :story'),
            {"story": story.id, "published": candidate.publishedAt},
        )
        return True


def medoid_of(group: list[Candidate]) -> Candidate:
    """Scores each member by its summed cosine similarity to the other members. On an even, symmetric group (two members above
    all) every member scores the same and the tie-break alone decides, so it must run over stable data, never the id (#107): a fresh
    corpus gets fresh UUIDs, and an id-keyed tie-break would re-pick the medoid, and with it the fallback title and slug, on every
    run over the same reporting. Earlier reporting wins, then the lower title (by UTF-16 code unit, as JavaScript compares)."""
    best, best_total = group[0], -math.inf
    for member in group:
        total = 0.0
        for other in group:
            if other is not member:
                total += cosine_similarity(member, other)
        if total > best_total or (total == best_total and _breaks_tie(member, best)):
            best, best_total = member, total
    return best


def _breaks_tie(member: Candidate, best: Candidate) -> bool:
    if _ms(member.publishedAt) != _ms(best.publishedAt):
        return _ms(member.publishedAt) < _ms(best.publishedAt)
    return _utf16(member.title) < _utf16(best.title)


class GroupNotCorroborated(Exception):
    pass


@dataclass
class SeededStory:
    """What a committed Story hands back so it can be named outside the transaction (#51)."""

    id: uuid.UUID
    medoidId: uuid.UUID
    headlines: list[str]
    members: int


def seed_story(engine: Engine, group: list[Candidate], clustering_run_id: uuid.UUID) -> SeededStory | None:
    try:
        with engine.begin() as conn:
            return _seed_story(conn, group, clustering_run_id)
    except GroupNotCorroborated:
        return None


def _corroborated(members: list[Candidate]) -> bool:
    return len(members) >= 2 and len({m.publisherId for m in members}) >= 2


def _seed_story(conn: Connection, group: list[Candidate], clustering_run_id: uuid.UUID) -> SeededStory:
    # Lock and revalidate the would-be members before deriving the medoid. Enrichment can NULL a vector while the pairwise pass is in
    # memory; an Article that no longer joins must not name or score the surviving Story.
    current: list[Candidate] = []
    for member in sorted(group, key=lambda m: str(m.id)):
        row = conn.execute(
            text('SELECT "publisherId" FROM "articles" WHERE "id" = :id AND "storyId" IS NULL AND "embedding" = CAST(:vector AS vector) FOR UPDATE'),
            {"id": member.id, "vector": to_vector_literal(member.vector)},
        ).first()
        if row is not None and row.publisherId == member.publisherId:
            current.append(member)
    if len(current) != len(group) or not _corroborated(current):
        raise GroupNotCorroborated

    medoid = medoid_of(current)
    story_id = conn.execute(
        text('INSERT INTO "stories" ("slug", "title", "summary", "category", "firstSeenAt", "lastSeenAt", "clusteringRunId") '
             'VALUES (:slug, :title, NULL, :category, :seen, :seen, :run) RETURNING "id"'),
        {"slug": story_slug(medoid.title, medoid.id), "title": medoid.title, "category": DEFAULT_STORY_CATEGORY, "seen": medoid.publishedAt, "run": clustering_run_id},
    ).scalar_one()

    attached: list[Candidate] = []
    for member in current:
        updated = conn.execute(
            text('UPDATE "articles" SET "storyId" = :story, "storyAssignmentStatus" = \'auto_accepted\', "storyAssignmentScore" = :score '
                 'WHERE "id" = :id AND "storyId" IS NULL RETURNING "id"'),
            {"story": story_id, "score": cosine_similarity(member, medoid), "id": member.id},
        ).rowcount
        if updated == 1:
            attached.append(member)
    if not _corroborated(attached):
        raise GroupNotCorroborated

    times = [m.publishedAt for m in attached]
    conn.execute(text('UPDATE "stories" SET "firstSeenAt" = :first, "lastSeenAt" = :last WHERE "id" = :id'), {"id": story_id, "first": min(times), "last": max(times)})
    return SeededStory(
        id=story_id, medoidId=medoid.id, members=len(attached),
        # Medoid first: it is the cluster's centre, and a deterministic order keeps the prompt, and so the Mock's answer, reproducible.
        headlines=[medoid.title, *[m.title for m in attached if m.id != medoid.id]],
    )


def likely_matches(candidates: list[Candidate], threshold: float) -> Iterator[tuple[Candidate, list[Candidate]]]:
    """Each candidate with every candidate that could score at or above the threshold against it, itself included, in the given order.
    The margin is far wider than the rounding between this product and `cosine_similarity`, which stays the one that decides."""
    if not candidates:
        return
    unit = np.array([c.vector for c in candidates], dtype=float)
    norms = np.sqrt([c.norm for c in candidates])
    norms[norms == 0] = 1  # a zero vector scores 0 against everything, as in `cosine_similarity`
    unit /= norms[:, None]
    for start in range(0, len(candidates), MATCH_BLOCK):
        near = unit[start:start + MATCH_BLOCK] @ unit.T >= threshold - 1e-9
        for seed, row in zip(candidates[start:start + MATCH_BLOCK], near):
            yield seed, [candidates[i] for i in np.flatnonzero(row)]


def seed_stories(engine: Engine, candidates: list[Candidate], deps: ClusteringDeps, tally: dict[str, int], clustering_run_id: uuid.UUID) -> None:
    placed: set[uuid.UUID] = set()
    # shortcut: a pass holds every candidate's vector twice, here and in `likely_matches`, about 20 KB each (134 MB at 6,600).
    # Match in slices or in SQL before the backlog passes about 25,000 on a 2 GiB host.
    for seed, others in likely_matches(candidates, deps.similarity_threshold):
        if seed.id in placed:
            continue
        corroborator = next(
            (other for other in others
             if other.id != seed.id and other.id not in placed and other.publisherId != seed.publisherId
             and cosine_similarity(seed, other) >= deps.similarity_threshold),
            None,
        )
        if corroborator is None:
            continue
        group = [seed, corroborator]
        for other in others:
            if any(member.id == other.id for member in group) or other.id in placed:
                continue
            if all(cosine_similarity(member, other) >= deps.similarity_threshold for member in group):
                group.append(other)
        seeded = seed_story(engine, group, clustering_run_id)
        if seeded is None:
            continue
        tally["seeded"] += seeded.members
        tally["storiesCreated"] += 1
        # Exactly here, and nowhere else: one call for one Story that did not exist a moment ago. Not per Article, not per run, and
        # never for an existing Story.
        # shortcut: serial and uncached, so a run's wall clock grows by up to STORY_NAMING_TIMEOUT_MS per new Story. Batch the
        # names into one call, or cache on a content hash (AGENTS.md), once a run seeds enough Stories for that to be measurable.
        name_new_story(engine, deps.namer, seeded.id, seeded.medoidId, seeded.headlines)
        placed.update(member.id for member in group)


def run_clustering(engine: Engine, deps: ClusteringDeps) -> dict[str, Any]:
    """One pass. Never raises for a failed pass: the ClusteringRun row says `failed` with the reason. Returns the row."""
    started = truncate_ms(datetime.now(UTC))
    with engine.begin() as conn:
        run_id = conn.execute(
            text('INSERT INTO "clustering_runs" ("status", "startedAt") VALUES (\'running\', :started) RETURNING "id"'), {"started": started}
        ).scalar_one()
    embedded = considered = assigned = held = 0
    tally = {"seeded": 0, "storiesCreated": 0}

    def ledger() -> dict[str, int]:
        return {
            "embedded": embedded, "considered": considered, "assigned": assigned, "heldForReview": held, "seeded": tally["seeded"],
            "unclustered": considered - assigned - held - tally["seeded"], "storiesCreated": tally["storiesCreated"],
        }

    status, error_summary = "succeeded", None
    try:
        void_proposals_awaiting_re_embedding(engine)
        embedded = embed_eligible_articles(engine, deps.embedder, deps.embed_batch_size)
        recompute_story_centroids(engine)

        candidates = load_candidates(engine)
        considered = len(candidates)
        curated = curated_story_ids(engine)
        rejected = rejected_stories_by_article(engine)
        seen_since = datetime.now(UTC) - timedelta(hours=deps.recency_window_hours)
        unassigned: list[Candidate] = []

        # shortcut: two round trips per candidate, as in the reference. Move scoring into one set query if an hourly pass becomes slow.
        for candidate in candidates:
            nearest = nearest_story(engine, candidate.vector, seen_since, [*curated, *rejected.get(candidate.id, [])])
            outcome = nearest and outcome_for(nearest.similarity, deps.similarity_threshold)
            if nearest and outcome and assign_to_story(engine, candidate, nearest, outcome):
                if outcome == ACCEPTED_ASSIGNMENT:
                    assigned += 1
                else:
                    held += 1
            else:
                # Only Articles that matched nothing at all go on to seed: an Article held for review is already claimed by a
                # proposal, and seeding it into a second Story would put it in two at once.
                unassigned.append(candidate)

        seed_stories(engine, unassigned, deps, tally, run_id)
        if assigned + tally["seeded"] > 0:
            recompute_story_centroids(engine)
        try:
            join_threads(engine, deps.namer)
        except Exception:  # noqa: BLE001  a pass that clustered has succeeded, with or without Threads (ADR-0047)
            log.exception("joining Stories into Threads failed")
            sentry_sdk.capture_exception()
    except Exception as exc:  # noqa: BLE001  a failed pass is a row, not a crash (ADR-0026)
        log.exception("clustering pass failed")
        sentry_sdk.capture_exception()  # the run records the failure and returns, so Celery's hook never sees it
        status, error_summary = "failed", str(exc)

    completed = truncate_ms(datetime.now(UTC))
    with engine.begin() as conn:
        conn.execute(
            text('UPDATE "clustering_runs" SET "status" = :status, "completedAt" = :completed, "embedded" = :embedded, "considered" = :considered, '
                 '"assigned" = :assigned, "heldForReview" = :held, "seeded" = :seeded, "unclustered" = :unclustered, '
                 '"storiesCreated" = :stories_created, "errorSummary" = :error WHERE "id" = :id'),
            {"id": run_id, "status": status, "completed": completed, "error": error_summary, "held": held, "embedded": embedded,
             "considered": considered, "assigned": assigned, "seeded": tally["seeded"], "unclustered": ledger()["unclustered"],
             "stories_created": tally["storiesCreated"]},
        )
        row = conn.execute(text('SELECT * FROM "clustering_runs" WHERE "id" = :id'), {"id": run_id}).mappings().one()
    if deps.cache is not None:
        invalidate_comparable_stories_cache(deps.cache)
    return dict(row)
