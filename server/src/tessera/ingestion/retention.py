"""Port of `backend/src/ingestion/retention.ts` (#45, #46): the GDELT firehose ages out after the Retention Window, so disk use has a ceiling.

Bounded on when the row was *stored* (`createdAt`), not on `publishedAt`: the ceiling is on ingest volume, and a document GDELT
reports with an old timestamp would otherwise be inserted, pruned and inserted again by the next window that carries it.

The DELETE is copied from the reference clause for clause. What it keeps, and why, is the invariant half of this module:
  - `metadata_only` only: anything above that rung is reporting Tessera acquired (an RSS excerpt on a GKG row, the Curated Corpus
    seeds as `manual_fixture`), never firehose metadata;
  - discovered by a GDELT connector, or by none (a connector an Admin deleted leaves its Articles behind, ON DELETE SET NULL);
  - `storyId IS NULL`: a Story member (accepted or pending review) is never pruned;
  - not a row of any frozen EvidenceSet: a saved analysis keeps rendering the claims that cite it.
GKG Annotations, EntityEdges and the other children go with the Article (ON DELETE CASCADE). That is the graph's Retention Window
(ADR-0028), not a defect: no reference rule keeps an Article alive for an edge.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Engine

from tessera.generation.evidence import truncate_ms

GDELT_RETENTION_DAYS = 7
EXPIRING_KINDS = ("gdelt_gkg", "gdelt_doc")

# shortcut: one unbatched DELETE per tick, no LIMIT (as in the reference). A database restored from a week-old dump deletes
# everything at once and holds the locks while it does; delete in `createdAt`-ordered slices if a pass ever takes long enough to notice.
PRUNE_SQL = text("""
    DELETE FROM "articles"
     WHERE "createdAt" < :cutoff
       AND "analysisTextMode" = 'metadata_only'
       AND ("discoveredByConnectorId" IS NULL
            OR "discoveredByConnectorId" IN (SELECT id FROM ingestion_connectors WHERE kind = ANY(:kinds)))
       AND "storyId" IS NULL
       AND NOT EXISTS (SELECT 1 FROM evidence_set_articles esa WHERE esa."articleId" = "articles"."id")
""")


def prune_expired_gdelt_articles(engine: Engine, now: datetime | None = None) -> int:
    """Returns how many Articles were deleted."""
    moment = truncate_ms(now or datetime.now(UTC))
    with engine.begin() as conn:
        return conn.execute(PRUNE_SQL, {"cutoff": moment - timedelta(days=GDELT_RETENTION_DAYS), "kinds": list(EXPIRING_KINDS)}).rowcount
