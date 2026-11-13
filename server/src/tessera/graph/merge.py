"""Port of `backend/src/graph/merge.ts`: what a merge of two Entities means, written once for the pass and for an Admin's accept.

A merge is remembered by normalized name before the Entity row goes, because every pass re-promotes each folded name it still finds
above the floor: deleting the row without writing the alias would undo the merge within the hour. Names are compared and ordered in
SQL (`LEAST`, `GREATEST`, `<`), never in Python: Postgres collation orders them, and `entity_merge_refusals` has a CHECK on that order.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

MERGE_PROPOSAL_DECISIONS = ("accept", "refuse")
MergeProposalDecision = Literal["accept", "refuse"]


@dataclass(frozen=True)
class MergeSide:
    """One side of a merge as both callers hold it. `feature_key` is the coalesced form the alias and refusal tables store."""

    id: uuid.UUID
    kind: str
    normalized_name: str
    feature_key: str


def refusal_key_sql(one: str, other: str) -> tuple[str, str]:
    """The key `entity_merge_refusals` stores an unordered pair under: the lesser normalized name in "A". One expression because
    the insert and the pass's read of the memory must agree on it, or a refusal silently stops matching the pair it was made about."""
    return f"LEAST({one}, {other})", f"GREATEST({one}, {other})"


def apply_entity_merge(conn: Connection, survivor: MergeSide, merged: MergeSide) -> None:
    """Folds `merged` into `survivor`, carrying its citations. Takes the caller's connection: the pass runs it inside its one
    transaction and an accept inside its own."""
    # Checked, not assumed: the alias is keyed on the merged side and a refusal on the survivor's. A cross-kind pair would fold
    # `Ford` the company into `Ford` the person, and a wrong merge costs more than a missed one.
    if survivor.kind != merged.kind or survivor.feature_key != merged.feature_key:
        raise ValueError(
            f"refusing a merge across kinds or FeatureIDs: "
            f"{merged.kind}/{merged.feature_key or '—'} into {survivor.kind}/{survivor.feature_key or '—'}"
        )

    params = {"kind": merged.kind, "merged_name": merged.normalized_name, "feature_key": merged.feature_key, "survivor_name": survivor.normalized_name}
    conn.execute(
        text('INSERT INTO "entity_aliases" ("kind", "normalizedName", "featureKey", "targetNormalizedName") '
             'VALUES (:kind, :merged_name, :feature_key, :survivor_name) '
             'ON CONFLICT ("kind", "normalizedName", "featureKey") DO UPDATE SET "targetNormalizedName" = EXCLUDED."targetNormalizedName"'),
        params,
    )
    # Every stored target stays terminal: a name that folded into the one being merged away now folds into the survivor.
    conn.execute(
        text('UPDATE "entity_aliases" SET "targetNormalizedName" = :survivor_name '
             'WHERE "kind" = :kind AND "featureKey" = :feature_key AND "targetNormalizedName" = :merged_name AND "normalizedName" <> :survivor_name'),
        params,
    )
    # An insert of rows and not an UPDATE of ids: an edge is identified by its pair, so re-pointing one endpoint would collide with
    # an edge the survivor already has for the same Article. ON CONFLICT DO NOTHING folds the overlap, one row per (pair, Article).
    conn.execute(
        text('INSERT INTO "entity_edges" ("entityAId", "entityBId", "articleId") '
             'SELECT LEAST(CAST(:survivor AS uuid), moved."other"), GREATEST(CAST(:survivor AS uuid), moved."other"), moved."articleId" '
             'FROM (SELECT CASE WHEN e."entityAId" = CAST(:merged AS uuid) THEN e."entityBId" ELSE e."entityAId" END AS "other", e."articleId" '
             '        FROM "entity_edges" e WHERE e."entityAId" = CAST(:merged AS uuid) OR e."entityBId" = CAST(:merged AS uuid)) moved '
             'WHERE moved."other" <> CAST(:survivor AS uuid) ON CONFLICT DO NOTHING'),
        {"survivor": survivor.id, "merged": merged.id},
    )
    # Deleted, not tombstoned. Leftover edges and any proposal naming it go by cascade, this one included on the Admin path.
    conn.execute(text('DELETE FROM "entities" WHERE "id" = :id'), {"id": merged.id})


def decide_merge_proposal(
    engine: Engine, proposal_text: str, decision: MergeProposalDecision, decided_by_user_id: uuid.UUID | None
) -> dict[str, Any] | None:
    """An Admin's decision on one held proposal. None where there is nothing to decide (no such proposal, one another operator
    decided first, one a pass rebuilt away): the route answers 404. `proposal_text` is the caller's id as spelled, and is echoed."""
    with engine.begin() as conn:
        # Locked first and alone, so two operators deciding the same proposal queue rather than both acting on it.
        proposal = conn.execute(
            text('SELECT "survivorEntityId", "mergedEntityId" FROM "entity_merge_proposals" WHERE "id" = CAST(:id AS uuid) FOR UPDATE'),
            {"id": proposal_text},
        ).first()
        if proposal is None:
            return None

        # Both Entities in id order, the order every writer here locks in, so overlapping decisions wait instead of deadlocking.
        # This is also what serialises a decision against a pass, which rebuilds proposals inside its own transaction.
        sides = conn.execute(
            text('SELECT "id", "kind", "normalizedName", COALESCE("featureId", \'\') AS "featureKey" FROM "entities" '
                 'WHERE "id" = ANY(CAST(:ids AS uuid[])) ORDER BY "id" FOR UPDATE'),
            {"ids": [proposal.survivorEntityId, proposal.mergedEntityId]},
        ).all()
        by_id = {row.id: MergeSide(row.id, row.kind, row.normalizedName, row.featureKey) for row in sides}
        survivor, merged = by_id.get(proposal.survivorEntityId), by_id.get(proposal.mergedEntityId)
        if survivor is None or merged is None:
            return None

        if decision == "refuse":
            # Keyed on the names and nothing else, so it outlives both Entities. DO NOTHING: refusing an already-refused pair is
            # the same answer, and the earlier refusal and its author stand.
            name_a, name_b = refusal_key_sql("CAST(:one AS text)", "CAST(:other AS text)")
            conn.execute(
                text(f'INSERT INTO "entity_merge_refusals" ("kind", "featureKey", "normalizedNameA", "normalizedNameB", "refusedByUserId") '
                     f'VALUES (:kind, :feature_key, {name_a}, {name_b}, :user) ON CONFLICT DO NOTHING'),
                {"kind": survivor.kind, "feature_key": survivor.feature_key, "one": survivor.normalized_name, "other": merged.normalized_name,
                 "user": decided_by_user_id},
            )
            # Both Entities stand and keep their edges; only the proposal goes. The refusal stops the next pass making it again.
            conn.execute(text('DELETE FROM "entity_merge_proposals" WHERE "id" = CAST(:id AS uuid)'), {"id": proposal_text})
        else:
            apply_entity_merge(conn, survivor, merged)

    return {"proposalId": proposal_text, "decision": decision, "survivorEntityId": survivor.id, "mergedEntityId": merged.id}
