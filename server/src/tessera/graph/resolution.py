"""Port of `runEntityResolution` in `backend/src/graph/runEntityResolution.ts` (ADR-0012, ADR-0019, ADR-0028): the graph's one write path.

Every pass works out the whole graph inside one transaction and writes what changed, so a reader sees the previous graph until this one
commits and a failure leaves the previous graph intact. The SQL is the reference's, with `$n` turned into named binds, except that
`stage_merge_candidates` finds its pairs through an index and `rebuild_edges` writes only the difference (#266). Two things in it are
about the database and not the port, so they are kept exactly:

- Names are folded and ordered by Postgres (`normalized_name_sql`, `LEAST`, `<`), never by Python: `lower()` and code-point order
  differ from Postgres', and a refusal is keyed on the folded name.
- A threshold meeting a `real` column is cast to `real` (`CAST(:auto AS real)`), as the reference's untyped `$1` is inferred. psycopg
  binds a Python float as float8, and `0.9::real` (0.89999998) is below `0.9::float8`, so an uncast bind would turn a pair scoring
  exactly 0.9 into a proposal here and a merge there.
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import sentry_sdk
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from tessera.generation.evidence import truncate_ms
from tessera.graph.config import PROMOTABLE_KINDS
from tessera.graph.edge_bound import both_ends_bound_sql
from tessera.graph.merge import MergeSide, apply_entity_merge, refusal_key_sql
from tessera.ingestion.retention import GRAPH_WRITE_LOCK
from tessera.market.tickers import apply_curated_tickers
from tessera.settings import Settings

log = logging.getLogger("tessera.graph")


def normalized_name_sql(column: str) -> str:
    """The fold identity is decided on: case, punctuation and whitespace, in one SQL expression because the retained window holds
    millions of occurrences. `[:alnum:]` and not `a-z0-9`, which would fold `José` to `jos`. Both colons are escaped because
    `text()` would otherwise read `:alnum` as a bind (and leaves a lone `\\:` in place when a word character is not what follows)."""
    return f"btrim(regexp_replace(lower({column}), '[^[\\:alnum\\:]]+', ' ', 'g'))"


# A location's identity includes GKG's gazetteer id; '' and not NULL inside the pass, because NULL never equals NULL and a GROUP BY
# on a nullable id would split one name into a row per occurrence. Re-nullified on the way into `entities`.
FEATURE_KEY_SQL = """COALESCE(CASE WHEN ga."kind" = 'location' THEN ga."locationDetail" ->> 'featureId' END, '')"""

# The merge memory, read into the fold: a name merged away resolves to the name it folds into, everywhere the pass decides identity.
# One LEFT JOIN and not a recursive walk, because every stored target is terminal.
ALIAS_JOIN_SQL = f"""LEFT JOIN "entity_aliases" al
         ON al."kind" = ga."kind"
        AND al."normalizedName" = {normalized_name_sql('ga."surfaceName"')}
        AND al."featureKey" = {FEATURE_KEY_SQL}"""

RESOLVED_NAME_SQL = f"""COALESCE(al."targetNormalizedName", {normalized_name_sql('ga."surfaceName"')})"""


def refused_pair_sql(kind: str, feature_key: str, one: str, other: str) -> str:
    """Is this pair one an Admin has already refused? Read through the same aliases the fold reads, because the names a refusal was
    made about can themselves be merged away afterwards. Both stored names are resolved and the pair re-ordered afterwards, since a
    fold can move which of the two is the lesser."""
    name_a, name_b = refusal_key_sql(one, other)
    refused_a, refused_b = refusal_key_sql('COALESCE(ra."targetNormalizedName", r."normalizedNameA")', 'COALESCE(rb."targetNormalizedName", r."normalizedNameB")')
    return f"""EXISTS (
          SELECT 1 FROM "entity_merge_refusals" r
            LEFT JOIN "entity_aliases" ra
                   ON ra."kind" = r."kind" AND ra."featureKey" = r."featureKey"
                  AND ra."normalizedName" = r."normalizedNameA"
            LEFT JOIN "entity_aliases" rb
                   ON rb."kind" = r."kind" AND rb."featureKey" = r."featureKey"
                  AND rb."normalizedName" = r."normalizedNameB"
           WHERE r."kind" = {kind} AND r."featureKey" = {feature_key}
             AND {refused_a} = {name_a} AND {refused_b} = {name_b}
        )"""


def read_counts(conn: Connection) -> tuple[int, int]:
    """What the pass read, before the floor decided anything about it."""
    row = conn.execute(
        text('SELECT COUNT(*)::int AS annotations, COUNT(DISTINCT "articleId")::int AS articles FROM "gkg_annotations" WHERE "kind" = ANY(CAST(:kinds AS varchar[]))'),
        {"kinds": PROMOTABLE_KINDS},
    ).one()
    return row.annotations, row.articles


def stage_candidates(conn: Connection) -> None:
    """Every promotable occurrence, folded and grouped into the candidate names a floor can be applied to, with the surface form each
    will be displayed under. A temp table: the count, the promotion and the demotion all need the same answer to agree."""
    conn.execute(
        text(f"""CREATE TEMP TABLE "resolution_candidate" ON COMMIT DROP AS
     WITH folded AS (
       SELECT ga."kind",
              {RESOLVED_NAME_SQL} AS "normalizedName",
              {FEATURE_KEY_SQL} AS "featureKey",
              ga."surfaceName",
              ga."articleId"
         FROM "gkg_annotations" ga
         {ALIAS_JOIN_SQL}
        WHERE ga."kind" = ANY(CAST(:kinds AS varchar[]))
     ),
     named AS (SELECT * FROM folded WHERE "normalizedName" <> ''),
     grouped AS (
       SELECT "kind", "normalizedName", "featureKey", COUNT(DISTINCT "articleId")::int AS "articleCount"
         FROM named GROUP BY 1, 2, 3
     ),
     canonical AS (
       SELECT "kind", "normalizedName", "featureKey", "surfaceName",
              ROW_NUMBER() OVER (PARTITION BY "kind", "normalizedName", "featureKey"
                                 ORDER BY COUNT(*) DESC, "surfaceName" ASC) AS "rank"
         FROM named GROUP BY 1, 2, 3, 4
     )
     SELECT g."kind", g."normalizedName", g."featureKey", g."articleCount",
            c."surfaceName" AS "canonicalName"
       FROM grouped g
       JOIN canonical c USING ("kind", "normalizedName", "featureKey")
      WHERE c."rank" = 1"""),
        {"kinds": PROMOTABLE_KINDS},
    )


def promote(conn: Connection, floor: int) -> None:
    """ON CONFLICT rather than delete-and-reinsert, so an Entity that stays promoted keeps its id across passes. The canonical name
    is refreshed because the most frequent surface form can move as the window rolls."""
    conn.execute(
        text("""INSERT INTO "entities" ("kind", "canonicalName", "normalizedName", "featureId")
     SELECT "kind", "canonicalName", "normalizedName", NULLIF("featureKey", '')
       FROM "resolution_candidate" WHERE "articleCount" >= CAST(:floor AS integer)
     ON CONFLICT ("kind", "normalizedName", (COALESCE("featureId", '')))
     DO UPDATE SET "canonicalName" = EXCLUDED."canonicalName\""""),
        {"floor": floor},
    )


def demote(conn: Connection, floor: int) -> int:
    """An Entity whose annotations have aged out of the retained window leaves the working set (ADR-0028). Its edges go by cascade."""
    result = conn.execute(
        text("""DELETE FROM "entities" e
      WHERE NOT EXISTS (
        SELECT 1 FROM "resolution_candidate" c
         WHERE c."kind" = e."kind"
           AND c."normalizedName" = e."normalizedName"
           AND c."featureKey" = COALESCE(e."featureId", '')
           AND c."articleCount" >= CAST(:floor AS integer)
      )"""),
        {"floor": floor},
    )
    return result.rowcount


def stage_mentions(conn: Connection) -> None:
    """Which Entity each Article names, by joining the annotations back through the same fold that promoted them."""
    conn.execute(
        text(f"""CREATE TEMP TABLE "resolution_mention" ON COMMIT DROP AS
     SELECT DISTINCT ga."articleId", e."id" AS "entityId"
       FROM "gkg_annotations" ga
       {ALIAS_JOIN_SQL}
       JOIN "entities" e
         ON e."kind" = ga."kind"
        AND e."normalizedName" = {RESOLVED_NAME_SQL}
        AND COALESCE(e."featureId", '') = {FEATURE_KEY_SQL}
      WHERE ga."kind" = ANY(CAST(:kinds AS varchar[]))"""),
        {"kinds": PROMOTABLE_KINDS},
    )


def stage_merge_candidates(conn: Connection, review_similarity: float) -> None:
    """Names that look like each other, above the review floor, oriented and filtered down to the pairs still open to a decision.
    Same-kind and same-FeatureID only. `%` only shortlists, through the trigram index; `similarity(a, b) >= bar` decides. `%` compares
    in float8 where the bar is `real`, so its own bar sits a sliver lower or a pair exactly on the bar would be lost."""
    conn.execute(
        text("""CREATE TEMP TABLE "resolution_promoted" ON COMMIT DROP AS
     SELECT e."id", e."kind", e."normalizedName",
            COALESCE(e."featureId", '') AS "featureKey", c."articleCount"
       FROM "entities" e
       JOIN "resolution_candidate" c
         ON c."kind" = e."kind"
        AND c."normalizedName" = e."normalizedName"
        AND c."featureKey" = COALESCE(e."featureId", '')""")
    )
    conn.execute(text('CREATE INDEX ON "resolution_promoted" USING gin ("normalizedName" gin_trgm_ops)'))
    conn.execute(text('ANALYZE "resolution_promoted"'))
    conn.execute(  # `true`: for this transaction only
        text("SELECT set_config('pg_trgm.similarity_threshold', GREATEST(CAST(:review AS float8) - 1e-6, 0)::text, true)"),
        {"review": review_similarity},
    )
    conn.execute(
        text(f"""CREATE TEMP TABLE "resolution_merge_candidate" ON COMMIT DROP AS
     SELECT s."id" AS "survivorEntityId", m."id" AS "mergedEntityId",
            s."kind", s."featureKey",
            s."normalizedName" AS "survivorName", m."normalizedName" AS "mergedName",
            s."articleCount" AS "survivorArticleCount", m."articleCount" AS "mergedArticleCount",
            similarity(s."normalizedName", m."normalizedName") AS "similarity"
       FROM "resolution_promoted" s
       JOIN "resolution_promoted" m
         ON m."normalizedName" % s."normalizedName"
        AND m."kind" = s."kind" AND m."featureKey" = s."featureKey"
        -- Each unordered pair appears once, already oriented: the better-attested name survives, ties by name.
        AND (s."articleCount" > m."articleCount"
             OR (s."articleCount" = m."articleCount" AND s."normalizedName" < m."normalizedName"))
      WHERE similarity(s."normalizedName", m."normalizedName") >= CAST(:review AS real)
        AND NOT {refused_pair_sql('s."kind"', 's."featureKey"', 's."normalizedName"', 'm."normalizedName"')}"""),
        {"review": review_similarity},
    )


def resolve_merges(conn: Connection, settings: Settings) -> tuple[int, int]:
    """Above the automatic bar the pass merges; in the band beneath it the pair is held for an Admin and nothing changes. Returns
    (merged, proposed). The merges run one at a time because they compose: A~B and A~C fold into A, and the second must see the first."""
    auto = settings.graph_entity_merge_auto_similarity
    stage_merge_candidates(conn, settings.graph_entity_merge_review_similarity)

    automatic = conn.execute(
        text("""SELECT "survivorEntityId", "mergedEntityId", "kind", "featureKey", "survivorName", "mergedName"
       FROM "resolution_merge_candidate"
      WHERE "similarity" >= CAST(:auto AS real)
      ORDER BY "similarity" DESC, "survivorName", "mergedName\""""),
        {"auto": auto},
    ).all()

    merged = 0
    for pair in automatic:
        # A name merged away earlier in this loop is gone, so a later pair naming it has already been decided.
        live = conn.execute(
            text('SELECT COUNT(*)::int AS live FROM "entities" WHERE "id" = ANY(CAST(:ids AS uuid[]))'),
            {"ids": [pair.survivorEntityId, pair.mergedEntityId]},
        ).scalar_one()
        if live != 2:
            continue
        apply_entity_merge(
            conn,
            MergeSide(pair.survivorEntityId, pair.kind, pair.survivorName, pair.featureKey),
            MergeSide(pair.mergedEntityId, pair.kind, pair.mergedName, pair.featureKey),
        )
        merged += 1

    # The merges wrote aliases, so the refusal memory reads differently now than at staging (folding A into C brings (C, B) under a
    # refusal made about (A, B)). Re-read here rather than left to the next pass.
    conn.execute(text(f'DELETE FROM "resolution_merge_candidate" c WHERE {refused_pair_sql("c.\"kind\"", "c.\"featureKey\"", "c.\"survivorName\"", "c.\"mergedName\"")}'))

    # Upserted on the pair: a proposal's *id* is what an Admin's decision names, and an id regenerated hourly would 404 every decision
    # made against a queue older than one pass. The join back to `entities` excludes pairs merged away above.
    conn.execute(
        text("""INSERT INTO "entity_merge_proposals"
       ("survivorEntityId", "mergedEntityId", "similarity", "survivorArticleCount", "mergedArticleCount")
     SELECT c."survivorEntityId", c."mergedEntityId", c."similarity",
            c."survivorArticleCount", c."mergedArticleCount"
       FROM "resolution_merge_candidate" c
       JOIN "entities" s ON s."id" = c."survivorEntityId"
       JOIN "entities" m ON m."id" = c."mergedEntityId"
      WHERE c."similarity" < CAST(:auto AS real)
     ON CONFLICT ("survivorEntityId", "mergedEntityId")
     DO UPDATE SET "similarity" = EXCLUDED."similarity",
                   "survivorArticleCount" = EXCLUDED."survivorArticleCount",
                   "mergedArticleCount" = EXCLUDED."mergedArticleCount\""""),
        {"auto": auto},
    )
    # What this pass no longer stages stops being a proposal (a pair that left the band, one refused since, one the fold re-oriented).
    conn.execute(
        text("""DELETE FROM "entity_merge_proposals" p
      WHERE NOT EXISTS (
        SELECT 1 FROM "resolution_merge_candidate" c
         WHERE c."survivorEntityId" = p."survivorEntityId"
           AND c."mergedEntityId" = p."mergedEntityId"
           AND c."similarity" < CAST(:auto AS real)
      )"""),
        {"auto": auto},
    )
    proposed = conn.execute(text('SELECT COUNT(*)::int FROM "entity_merge_proposals"')).scalar_one()
    return merged, proposed


def rebuild_edges(conn: Connection, edges_per_entity: int) -> int:
    """The co-occurrence graph, worked out whole: one citation row per pair per Article, for the pairs among the strongest
    EDGES_PER_ENTITY of either endpoint (`both_ends_bound_sql`, shared with the read path). A mention row is distinct per (Article,
    Entity), so a pair is observed at most once per Article and the weight is a count of Articles. `m2.entityId > m1.entityId` is
    Postgres' uuid order, which is what the `entityAId < entityBId` CHECK compares. Only the difference is written: most citations
    outlive an hour, and rewriting millions of unchanged rows was most of a pass."""
    conn.execute(
        text(f"""CREATE TEMP TABLE "resolution_edge" ON COMMIT DROP AS
     WITH cite AS MATERIALIZED (
       SELECT m1."entityId" AS a, m2."entityId" AS b, m1."articleId"
         FROM "resolution_mention" m1
         JOIN "resolution_mention" m2
           ON m2."articleId" = m1."articleId" AND m2."entityId" > m1."entityId"
     ),
     pair AS (SELECT a, b, COUNT(*)::int AS w FROM cite GROUP BY 1, 2),
     {both_ends_bound_sql("CAST(:bound AS integer)")}
     SELECT c.a AS "entityAId", c.b AS "entityBId", c."articleId" FROM cite c JOIN kept k ON k.a = c.a AND k.b = c.b"""),
        {"bound": edges_per_entity},
    )
    conn.execute(text('ANALYZE "resolution_edge"'))
    same_edge = 'o."entityAId" = e."entityAId" AND o."entityBId" = e."entityBId" AND o."articleId" = e."articleId"'
    conn.execute(text(f'DELETE FROM "entity_edges" e WHERE NOT EXISTS (SELECT 1 FROM "resolution_edge" o WHERE {same_edge})'))
    conn.execute(
        text('INSERT INTO "entity_edges" ("entityAId", "entityBId", "articleId") '
             'SELECT e."entityAId", e."entityBId", e."articleId" FROM "resolution_edge" e '
             f'WHERE NOT EXISTS (SELECT 1 FROM "entity_edges" o WHERE {same_edge})')
    )
    return conn.execute(text('SELECT COUNT(*)::int FROM (SELECT DISTINCT "entityAId", "entityBId" FROM "resolution_edge") p')).scalar_one()


def run_entity_resolution(engine: Engine, settings: Settings) -> dict[str, Any]:
    """One pass. Never raises for a failed pass: the EntityResolutionRun row says `failed` with the reason. Returns the row.

    What the pass *read* is true whether or not it committed, so a failed run states the size of the input it failed on. What it
    *wrote* is not (the transaction rolled back), so those counters are assigned only once it commits: a failed run reports nothing
    promoted, demoted, merged, proposed or built, and every candidate below the floor, which is what the graph now says about them."""
    run_id = _insert_run(engine)
    floor = settings.graph_entity_promotion_floor
    tally = {"annotationsRead": 0, "articlesRead": 0, "considered": 0, "promoted": 0, "demoted": 0, "edgesBuilt": 0, "merged": 0, "proposed": 0}

    def ledger() -> dict[str, int]:
        return {**tally, "belowFloor": tally["considered"] - tally["promoted"]}

    status, error_summary = "succeeded", None
    try:
        with engine.begin() as conn:
            conn.execute(text(f"SELECT pg_advisory_xact_lock({GRAPH_WRITE_LOCK})"))  # waits for a prune; a prune skips its turn for us
            tally["annotationsRead"], tally["articlesRead"] = read_counts(conn)
            stage_candidates(conn)
            counts = conn.execute(
                text('SELECT COUNT(*)::int AS considered, COUNT(*) FILTER (WHERE "articleCount" >= CAST(:floor AS integer))::int AS promoted FROM "resolution_candidate"'),
                {"floor": floor},
            ).one()
            tally["considered"] = counts.considered

            promote(conn, floor)
            apply_curated_tickers(conn)
            demoted = demote(conn, floor)
            # Between promotion and the edges, in that order: candidate generation compares names that are Entities (true only after
            # promote), and the graph is bounded per Entity, so merging first keeps EDGES_PER_ENTITY a bound on the nodes that remain.
            merged, proposed = resolve_merges(conn, settings)
            stage_mentions(conn)
            edges_built = rebuild_edges(conn, settings.graph_edges_per_entity)
        tally.update(promoted=counts.promoted, demoted=demoted, edgesBuilt=edges_built, merged=merged, proposed=proposed)
    except Exception as exc:  # noqa: BLE001  a failed pass is a row, not a crash
        log.exception("entity resolution pass failed")
        sentry_sdk.capture_exception()  # the run records the failure and returns, so Celery's hook never sees it
        status, error_summary = "failed", _failure_message(exc)

    return _finish_run(engine, run_id, status, ledger(), error_summary)


def _failure_message(exc: Exception) -> str:
    """What node-postgres puts in `err.message`: the server's primary message, without libpq's LINE/caret context."""
    orig = getattr(exc, "orig", None)
    primary = getattr(getattr(orig, "diag", None), "message_primary", None)
    return primary or str(orig or exc)


def _insert_run(engine: Engine) -> uuid.UUID:
    with engine.begin() as conn:
        return conn.execute(
            text('INSERT INTO "entity_resolution_runs" ("status", "startedAt") VALUES (\'running\', :started) RETURNING "id"'),
            {"started": truncate_ms(datetime.now(UTC))},
        ).scalar_one()


def _finish_run(engine: Engine, run_id: uuid.UUID, status: str, ledger: dict[str, int], error_summary: str | None) -> dict[str, Any]:
    with engine.begin() as conn:
        conn.execute(
            text('UPDATE "entity_resolution_runs" SET "status" = :status, "completedAt" = :completed, "annotationsRead" = :annotationsRead, '
                 '"articlesRead" = :articlesRead, "considered" = :considered, "promoted" = :promoted, "belowFloor" = :belowFloor, '
                 '"demoted" = :demoted, "edgesBuilt" = :edgesBuilt, "merged" = :merged, "proposed" = :proposed, "errorSummary" = :error '
                 'WHERE "id" = :id'),
            {"id": run_id, "status": status, "completed": truncate_ms(datetime.now(UTC)), "error": error_summary, **ledger},
        )
        return dict(conn.execute(text('SELECT * FROM "entity_resolution_runs" WHERE "id" = :id'), {"id": run_id}).mappings().one())
