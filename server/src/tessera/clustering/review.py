"""Port of `backend/src/clustering/review.ts`: the Admin half of ADR-0026's review band, what a person does with a proposal the job
would not commit on its own."""

import uuid
from typing import Literal

from sqlalchemy import text
from sqlalchemy.engine import Engine

from tessera.generation.comparable import invalidate_comparable_stories_cache
from tessera.lib.cache import Cache
from tessera.lib.story_membership import ACCEPTED_ASSIGNMENT, PENDING_ASSIGNMENT, accepted_centroid_sql

ASSIGNMENT_DECISIONS = ("accept", "reject")
AssignmentDecision = Literal["accept", "reject"]


def decide_pending_assignment(
    engine: Engine, cache: Cache | None, article_text: str, decision: AssignmentDecision, decided_by_user_id: uuid.UUID
) -> dict[str, object] | None:
    """None means there was no pending assignment to decide: a wrong id, or a decision that lost a race with another operator's.

    A transaction that locks every Article already assigned to the Story, in id order, before anything locks the Story itself.
    Clustering and merge use that same order: accepting changes a centroid, and so does an assignment in a concurrent run, so the
    writers must serialise or one commits against a mean the other has already moved."""
    article_id = uuid.UUID(article_text)
    with engine.begin() as conn:
        proposed = conn.execute(
            text('SELECT "storyId" FROM "articles" WHERE "id" = :id AND "storyAssignmentStatus" = :pending'),
            {"id": article_id, "pending": PENDING_ASSIGNMENT},
        ).first()
        if proposed is None:
            return None
        story_id = proposed.storyId

        # Every membership writer locks overlapping Article sets in id order before locking their Story. Revalidate the proposal
        # after waiting: a concurrent merge may have moved it while this transaction was between the two reads.
        members = conn.execute(
            text('SELECT "id", "storyAssignmentStatus" FROM "articles" WHERE "storyId" = :story ORDER BY "id" FOR UPDATE'), {"story": story_id}
        ).all()
        if not any(m.id == article_id and m.storyAssignmentStatus == PENDING_ASSIGNMENT for m in members):
            return None

        if decision == "reject":
            # Remembered before the membership is cleared: the pairing is what later runs must not re-propose, and the next
            # statement erases the only record of which Story it was proposed for.
            conn.execute(
                text('INSERT INTO "rejected_story_assignments" ("articleId", "storyId", "rejectedByUserId") VALUES (:article, :story, :user) '
                     'ON CONFLICT ("articleId", "storyId") DO NOTHING'),
                {"article": article_id, "story": story_id, "user": decided_by_user_id},
            )
            # Back to Unclustered, decision and score cleared with it: an Unclustered Article carries neither (ADR-0026), and a
            # leftover score would read as a membership that had been scored rather than one that was refused.
            conn.execute(
                text('UPDATE "articles" SET "storyId" = NULL, "storyAssignmentStatus" = NULL, "storyAssignmentScore" = NULL WHERE "id" = :id'),
                {"id": article_id},
            )
        else:
            # The score stays as the run wrote it: it records what produced this membership, and an Admin accepting a 0.8 has not
            # made it a 1.
            conn.execute(text('UPDATE "articles" SET "storyAssignmentStatus" = :accepted WHERE "id" = :id'), {"id": article_id, "accepted": ACCEPTED_ASSIGNMENT})
            # Now that it counts as a member it belongs in both of the Story's derived facts: the centroid the next run scores
            # candidates against, and the span the recency gate and browse both read. It is also an accepted transition, so the
            # update clock moves with it.
            conn.execute(
                text('UPDATE "stories" s SET "firstSeenAt" = LEAST(s."firstSeenAt", a."publishedAt"), "lastSeenAt" = GREATEST(s."lastSeenAt", a."publishedAt"), '
                     f'"embedding" = {accepted_centroid_sql("s")}, "lastUpdatedAt" = now() FROM "articles" a WHERE s."id" = :story AND a."id" = :article'),
                {"story": story_id, "article": article_id},
            )
    if cache is not None:
        invalidate_comparable_stories_cache(cache)
    return {"articleId": article_text, "storyId": story_id, "decision": decision}  # the id as the caller spelled it
