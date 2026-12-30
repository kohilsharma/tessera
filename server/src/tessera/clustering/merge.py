"""Port of `backend/src/clustering/merge.ts` (#52): the correction ADR-0026's deliberately tight threshold makes necessary.

The job errs towards two Stories rather than one wrong Story, so the operator surface has to be able to say "these are one event".
A merge deletes a row that Articles point at, so the refusals are the interesting part, and the snapshot it writes first is what
lets `unmerge_story` put every row back. The snapshot is JSONB and UUID arrays, written with the reference's JavaScript number and
date forms (`lib.encoding.dumps`): a score of `1` stays `1`, and a date has milliseconds.
"""

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from tessera.generation.comparable import invalidate_comparable_stories_cache
from tessera.lib.cache import Cache
from tessera.lib.encoding import dumps
from tessera.lib.story_membership import PENDING_ASSIGNMENT, accepted_centroid_set_sql, accepted_membership_sql


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping)


def _accepted_span(aggregate: str) -> str:
    return f'(SELECT {aggregate}(a."publishedAt") FROM "articles" a WHERE a."storyId" = s."id" AND {accepted_membership_sql("a")})'


def in_thread_sql(alias: str) -> str:
    """A Thread takes two: a `threadId` that no other Story has is in none (ADR-0047)."""
    return f'EXISTS (SELECT 1 FROM "stories" o WHERE o."threadId" = {alias}."threadId" AND o."id" <> {alias}."id")'


def _accepted_span_set_sql() -> str:
    return f'"firstSeenAt" = COALESCE({_accepted_span("min")}, s."firstSeenAt"), "lastSeenAt" = COALESCE({_accepted_span("max")}, s."lastSeenAt")'


def merge_stories(engine: Engine, cache: Cache | None, survivor_text: str, merged_text: str) -> dict[str, Any]:
    """`{"status": "merged", ...}` or `{"status": "refused", "reason": "not_found" | "same_story" | "curated"}`. The ids are the
    caller's UUID strings, compared as text before they are parsed: one id spelled in two cases is not "the same Story" to the
    reference, which finds one row for the pair and answers not_found."""
    # Guarded here rather than only in the route: "merge a Story into itself" would move its Articles onto the row about to be
    # deleted, and articles."storyId" cascades, so a self-merge is a request to delete a Story's reporting.
    if survivor_text == merged_text:
        return {"status": "refused", "reason": "same_story"}
    survivor_id, merged_id = uuid.UUID(survivor_text), uuid.UUID(merged_text)
    with engine.begin() as conn:
        result = _merge(conn, survivor_id, merged_id)
    if result["status"] == "merged":
        result = {**result, "survivorStoryId": survivor_text, "mergedStoryId": merged_text}  # echoed as the caller spelled them
        if cache is not None:
            invalidate_comparable_stories_cache(cache)
    return result


def _merge(conn: Connection, survivor_id: uuid.UUID, merged_id: uuid.UUID) -> dict[str, Any]:
    both = [survivor_id, merged_id]
    # Every membership writer locks Articles before its Story, with overlapping Article sets ordered by id. Review and clustering use
    # the same order, so a merge waits behind an in-flight decision instead of each holding the row the other needs.
    conn.execute(text('SELECT "id" FROM "articles" WHERE "storyId" = ANY(CAST(:ids AS uuid[])) ORDER BY "id" FOR UPDATE'), {"ids": both}).all()
    # Both Story rows also lock in id order so two operators merging the same pair in opposite directions queue instead of deadlocking.
    locked = conn.execute(text('SELECT "id" FROM "stories" WHERE "id" = ANY(CAST(:ids AS uuid[])) ORDER BY "id" FOR UPDATE'), {"ids": both}).all()
    if len(locked) != 2:
        return {"status": "refused", "reason": "not_found"}

    # ADR-0026 closes the Curated Corpus in both directions, and a merge by hand is the same move. `manual_fixture` is what makes a
    # Story curated (ADR-0007), so it is what is tested, on both sides.
    if conn.execute(
        text('SELECT DISTINCT "storyId" FROM "articles" WHERE "storyId" = ANY(CAST(:ids AS uuid[])) AND "analysisTextMode" = \'manual_fixture\''), {"ids": both}
    ).first() is not None:
        return {"status": "refused", "reason": "curated"}

    merged_row = _row(conn.execute(
        text('SELECT "id", "slug", "title", "summary", "category", "firstSeenAt", "lastSeenAt", "clusteringRunId", "createdAt", '
             '"threadId", "threadAskedAt", "threadRemovedAt", "shortHeadline", "grave" FROM "stories" WHERE "id" = :id'), {"id": merged_id}
    ).one())
    articles = [_row(r) for r in conn.execute(text('SELECT "id", "storyAssignmentStatus", "storyAssignmentScore" FROM "articles" WHERE "storyId" = :id'), {"id": merged_id})]
    rejected = [_row(r) for r in conn.execute(
        text('SELECT "articleId", "rejectedByUserId", "rejectedAt" FROM "rejected_story_assignments" WHERE "storyId" = :id'), {"id": merged_id}
    )]
    ids = {
        table: [r.id for r in conn.execute(text(f'SELECT "id" FROM "{table}" WHERE "storyId" = :id'), {"id": merged_id})]
        for table in ("evidence_sets", "generation_runs", "intelligence_briefs")
    }
    # The survivor's Thread stays, and it takes the merged Story's if it is in none (ADR-0047), unless an Admin took it out of one for good.
    # Then it isn't asked about for itself, or the unmerge couldn't tell the two answers apart. `survivorThread` is what it had before.
    survivor = conn.execute(
        text(f'SELECT s."threadId", s."threadAskedAt", s."threadRemovedAt", {in_thread_sql("s")} AS "inThread" FROM "stories" s WHERE s."id" = :id'), {"id": survivor_id}
    ).one()
    survivor_thread = None
    if merged_row["threadId"] is not None and not survivor.inThread and survivor.threadRemovedAt is None:
        survivor_thread = {"threadId": survivor.threadId, "threadAskedAt": survivor.threadAskedAt}
        conn.execute(
            text('UPDATE "stories" SET "threadId" = :thread, "threadAskedAt" = COALESCE("threadAskedAt", date_trunc(\'milliseconds\', now())) WHERE "id" = :id'),
            {"thread": merged_row["threadId"], "id": survivor_id})
    conn.execute(
        text('INSERT INTO "story_merge_records" ("survivorStoryId", "mergedStoryId", "mergedStory", "survivorThread", "articles", "rejectedAssignments", "evidenceSetIds", "generationRunIds", "briefIds") '
             'VALUES (:survivor, :merged, CAST(:story AS jsonb), CAST(:thread AS jsonb), CAST(:articles AS jsonb), CAST(:rejected AS jsonb), CAST(:evidence AS uuid[]), CAST(:runs AS uuid[]), CAST(:briefs AS uuid[]))'),
        {"survivor": survivor_id, "merged": merged_id, "story": dumps(merged_row), "articles": dumps(articles), "rejected": dumps(rejected),
         "thread": None if survivor_thread is None else dumps(survivor_thread),
         "evidence": ids["evidence_sets"], "runs": ids["generation_runs"], "briefs": ids["intelligence_briefs"]},
    )

    # Every Article, decision and score intact: an accepted member becomes a member of the survivor, and a proposal becomes a
    # proposal *for* the survivor, still awaiting the Admin who has not decided it. A merge corrects the Stories, not the judgements
    # about the Articles, and it never touches what cites them, because a Brief and an EvidenceSet pin Articles, not Stories.
    moved = conn.execute(text('UPDATE "articles" SET "storyId" = :survivor WHERE "storyId" = :merged'), {"survivor": survivor_id, "merged": merged_id}).rowcount

    # Recomputed from the membership the survivor has now rather than widened by what arrived: the same definition a run uses, so a
    # merge cannot leave a Story stating a mean or a span no member supports. Accepted members only, so a proposal that moved with the
    # rest still moves nothing (#50). COALESCE because both span columns are NOT NULL and a Story can hold no accepted member: leave
    # the old span rather than fail the merge. It is also an accepted-membership change by hand, so the update clock moves.
    conn.execute(
        text(f'UPDATE "stories" s SET {_accepted_span_set_sql()}, {accepted_centroid_set_sql("s")}, "lastUpdatedAt" = now() WHERE s."id" = :id'),
        {"id": survivor_id},
    )
    # The proposals rescored against the new centroid: a moved proposal's score was measured against a Story that no longer exists,
    # and nothing else would fix it (a run's candidates are Unclustered Articles, so the job never rescores a proposal). NULL
    # propagates through `<=>`, which is the honest answer where there is nothing to compare. It stays pending either way.
    conn.execute(
        text('UPDATE "articles" a SET "storyAssignmentScore" = 1 - (a."embedding" <=> s."embedding") FROM "stories" s '
             'WHERE s."id" = :id AND a."storyId" = :id AND a."storyAssignmentStatus" = :pending'),
        {"id": survivor_id, "pending": PENDING_ASSIGNMENT},
    )

    # #55: a Brief pins a GenerationRun, and both `generation_runs."storyId"` and `evidence_sets."storyId"` are ON DELETE CASCADE, so
    # deleting the emptied row below would take a reader's saved analysis with it. Repointed instead: a merge is the judgement that
    # these two Stories are one event. Briefs join for the same reason (`intelligence_briefs."storyId"` cascades too).
    for table in ("evidence_sets", "generation_runs", "intelligence_briefs"):
        conn.execute(text(f'UPDATE "{table}" SET "storyId" = :survivor WHERE "storyId" = :merged'), {"survivor": survivor_id, "merged": merged_id})

    # Deleted rather than marked (#52). Checked first because articles."storyId" is ON DELETE CASCADE: anything still pointing here
    # would be deleted with it, so a leftover row rolls the merge back instead of quietly destroying reporting.
    leftover = conn.execute(text('SELECT count(*)::int FROM "articles" WHERE "storyId" = :id'), {"id": merged_id}).scalar_one()
    if leftover != 0:
        raise RuntimeError(f"Refusing to delete Story {merged_id}: {leftover} Article(s) still reference it")
    conn.execute(text('DELETE FROM "stories" WHERE "id" = :id'), {"id": merged_id})
    # `rejected_story_assignments` is neither consulted nor carried over: the merge is the newer human judgement. A pairing refused for
    # the emptied Story is cascade-deleted with it, so that proposal can be made once more against the survivor.
    return {"status": "merged", "survivorStoryId": survivor_id, "mergedStoryId": merged_id, "movedArticles": moved}


def unmerge_story(engine: Engine, cache: Cache | None, merge_id: uuid.UUID) -> dict[str, Any]:
    """`{"status": "unmerged", ...}` or `{"status": "refused", "reason": "not_found" | "already_changed"}`."""
    with engine.begin() as conn:
        result = _unmerge(conn, merge_id)
    if result["status"] == "unmerged" and cache is not None:
        invalidate_comparable_stories_cache(cache)
    return result


def _unmerge(conn: Connection, merge_id: uuid.UUID) -> dict[str, Any]:
    # The Story before the record, as a merge, a removal and a pass that joins two Threads lock them.
    conn.execute(text('SELECT "id" FROM "stories" WHERE "id" = (SELECT "survivorStoryId" FROM "story_merge_records" WHERE "id" = :id) FOR UPDATE'), {"id": merge_id})
    record = conn.execute(
        text('SELECT "id", "survivorStoryId", "mergedStoryId", "mergedStory", "survivorThread", "articles", "rejectedAssignments", "evidenceSetIds", "generationRunIds", "briefIds", "createdAt" '
             'FROM "story_merge_records" WHERE "id" = :id FOR UPDATE'),
        {"id": merge_id},
    ).first()
    if record is None:
        return {"status": "refused", "reason": "not_found"}
    survivor_id, merged_id, story, articles = record.survivorStoryId, record.mergedStoryId, record.mergedStory, record.articles

    current = []
    if articles:
        current = conn.execute(
            text('SELECT "id" FROM "articles" WHERE "id" = ANY(CAST(:ids AS uuid[])) AND "storyId" = :survivor'),
            {"ids": [a["id"] for a in articles], "survivor": survivor_id},
        ).all()
    if len(current) != len(articles):
        return {"status": "refused", "reason": "already_changed"}
    if record.survivorThread is not None:
        _hand_back_thread(conn, record)
    # `.get`: a record written before revision 0006 knows neither `createdAt` nor the last five columns.
    conn.execute(
        text('INSERT INTO "stories" ("id", "slug", "title", "summary", "category", "firstSeenAt", "lastSeenAt", "clusteringRunId", "createdAt", '
             '"threadId", "threadAskedAt", "threadRemovedAt", "shortHeadline", "grave") '
             'VALUES (:id, :slug, :title, :summary, :category, :first, :last, :run, COALESCE(CAST(:created AS timestamptz), now()), :thread, :asked, :removed, :short, :grave)'),
        {"id": story["id"], "slug": story["slug"], "title": story["title"], "summary": story["summary"], "category": story["category"],
         "first": story["firstSeenAt"], "last": story["lastSeenAt"], "run": story["clusteringRunId"], "created": story.get("createdAt"),
         "thread": story.get("threadId"), "asked": story.get("threadAskedAt"), "removed": story.get("threadRemovedAt"), "short": story.get("shortHeadline"), "grave": story.get("grave")},
    )
    for article in articles:
        conn.execute(
            text('UPDATE "articles" SET "storyId" = :story, "storyAssignmentStatus" = :status, "storyAssignmentScore" = :score WHERE "id" = :id'),
            {"story": merged_id, "status": article["storyAssignmentStatus"], "score": article["storyAssignmentScore"], "id": article["id"]},
        )
    for rejection in record.rejectedAssignments:
        conn.execute(
            text('INSERT INTO "rejected_story_assignments" ("articleId", "storyId", "rejectedByUserId", "rejectedAt") VALUES (:article, :story, :user, :at) '
                 'ON CONFLICT ("articleId", "storyId") DO UPDATE SET "rejectedByUserId" = EXCLUDED."rejectedByUserId", "rejectedAt" = EXCLUDED."rejectedAt"'),
            {"article": rejection["articleId"], "story": merged_id, "user": rejection["rejectedByUserId"], "at": rejection["rejectedAt"]},
        )
    # Back with the runs they froze, so the restored Story's Briefs point at a Story its own analyses belong to again.
    for table, ids in (("evidence_sets", record.evidenceSetIds), ("generation_runs", record.generationRunIds), ("intelligence_briefs", record.briefIds)):
        if ids:
            conn.execute(text(f'UPDATE "{table}" SET "storyId" = :story WHERE "id" = ANY(CAST(:ids AS uuid[]))'), {"story": merged_id, "ids": ids})
    # Both spans, also the survivor's: a Thread is in the order of `firstSeenAt`.
    for story_id in (merged_id, survivor_id):
        conn.execute(text(f'UPDATE "stories" s SET {_accepted_span_set_sql()}, {accepted_centroid_set_sql("s")} WHERE s."id" = :id'), {"id": story_id})
    conn.execute(text('DELETE FROM "story_merge_records" WHERE "id" = :id'), {"id": merge_id})
    return {"status": "unmerged", "survivorStoryId": survivor_id, "restoredStoryId": merged_id, "restoredArticles": len(articles)}


def _hand_back_thread(conn: Connection, record: Any) -> None:
    """The survivor took its Thread from this merged Story. It gets back what it had before, unless another Story merged into it since has a
    Thread too: then it is in that one, as if this merge had never been, and what it had before waits for that Story's unmerge."""
    survivor = conn.execute(text('SELECT "threadId", "threadRemovedAt" FROM "stories" WHERE "id" = :id'), {"id": record.survivorStoryId}).one()
    if survivor.threadRemovedAt is not None:
        return
    # First the one it took a Thread from: that is where the present one came from.
    heir = conn.execute(
        text('SELECT "id", "mergedStory"->>\'threadId\' AS "threadId", "survivorThread" IS NOT NULL AS took FROM "story_merge_records" '
             'WHERE "survivorStoryId" = :survivor AND "createdAt" > :at AND "mergedStory"->>\'threadId\' IS NOT NULL ORDER BY took DESC, "createdAt" LIMIT 1'),
        {"survivor": record.survivorStoryId, "at": record.createdAt},
    ).first()
    if heir is None:
        conn.execute(text('UPDATE "stories" SET "threadId" = :thread, "threadAskedAt" = CAST(:asked AS timestamptz) WHERE "id" = :id'),
                     {"thread": record.survivorThread["threadId"], "asked": record.survivorThread["threadAskedAt"], "id": record.survivorStoryId})
        return
    conn.execute(text('UPDATE "story_merge_records" SET "survivorThread" = CAST(:before AS jsonb) WHERE "id" = :id'), {"before": dumps(record.survivorThread), "id": heir.id})
    if not heir.took:
        conn.execute(text('UPDATE "stories" SET "threadId" = :thread WHERE "id" = :id'), {"thread": heir.threadId, "id": record.survivorStoryId})


def retag_merges(conn: Connection, old: uuid.UUID, new: uuid.UUID) -> None:
    """The Thread `old` has become part of `new`: whatever an unmerge would put back into it comes back to that one."""
    for column in ("mergedStory", "survivorThread"):
        conn.execute(
            text(f'UPDATE "story_merge_records" SET "{column}" = jsonb_set("{column}", \'{{threadId}}\', to_jsonb(CAST(:new AS text))) '
                 f'WHERE "{column}"->>\'threadId\' = :old'), {"new": str(new), "old": str(old)})


def forget_thread_of_merged(conn: Connection, survivor_id: uuid.UUID, thread_id: uuid.UUID) -> None:
    """An Admin took the survivor out of the Thread, and with it what was merged into it: an unmerge doesn't put that half in again."""
    conn.execute(
        text('UPDATE "story_merge_records" SET "mergedStory" = jsonb_set("mergedStory", \'{threadId}\', \'null\') '
             'WHERE "survivorStoryId" = :survivor AND "mergedStory"->>\'threadId\' = :thread'), {"survivor": survivor_id, "thread": str(thread_id)})
