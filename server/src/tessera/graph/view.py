"""Port of `backend/src/graph/loadGraphView.ts` (reader half): the graph's one read seam.

Both pictures (`GET /graph` and one Entity's neighbourhood) and the evidence under an edge read through here. The SQL is
the reference's, with `$n` turned into named binds and `::type` on a bind written `CAST(... AS type)`, which `text()`
needs. Nothing here takes a caller's number: the bounds live in `config.py`; a Theme is the one thing a caller says, and
it only narrows.

AGENTS.md: this seam is the one documented exception to the accepted-membership join (ADR-0028). It reads the retained
firehose on purpose, and membership only LABELS a citation (`story`), never filters it. Do not add a filter.

Dict key order matters: the ETag hashes the response bytes, so keys follow Express's `res.json` order.
`load_proposal_citations` is the merge queue's reader.
"""

from typing import Any

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from tessera.graph.config import (
    GDELT_RETENTION_DAYS,
    GRAPH_EXCLUDED_NAMES_SQL,
    NEIGHBOURHOOD_DEPTH,
    PROPOSAL_SAMPLE_ARTICLES,
)
from tessera.graph.edge_bound import both_ends_bound_sql
from tessera.lib.story_membership import accepted_membership_sql
from tessera.settings import Settings

# The citations every statement reads, and the only place the Theme facet is applied: `:theme` is a Theme or NULL, and NULL
# is the whole graph. Applied to the citations rather than to the picture afterwards, so a facet narrows what an edge
# weighs and what a profile counts.
CITED_SQL = f"""
  cited AS (
    SELECT ee."entityAId", ee."entityBId", ee."articleId"
      FROM "entity_edges" ee
      JOIN "entities" ea ON ea."id" = ee."entityAId"
      JOIN "entities" eb ON eb."id" = ee."entityBId"
     WHERE (CAST(:theme AS text) IS NULL
        OR EXISTS (
             SELECT 1 FROM "gkg_annotations" ga
              WHERE ga."articleId" = ee."articleId"
                AND ga."kind" = 'theme'
                AND ga."surfaceName" = :theme
           ))
       AND ea."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})
       AND eb."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})
  )"""

# Presence read from the citations rather than `gkg_annotations` (millions of rows): an Entity nothing co-cites has no row
# here and is never drawn by the global view.
PRESENCE_SQL = """
  presence AS (
    SELECT "entityId", COUNT(DISTINCT "articleId")::int AS "articleCount"
      FROM (
        SELECT "entityAId" AS "entityId", "articleId" FROM cited
        UNION ALL
        SELECT "entityBId", "articleId" FROM cited
      ) cite
     GROUP BY "entityId"
  )"""

NODES_SQL = f"""
  WITH {CITED_SQL}, {PRESENCE_SQL}
  SELECT e."id", e."kind", e."canonicalName", p."articleCount"
    FROM presence p
   JOIN "entities" e ON e."id" = p."entityId"
   WHERE e."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})
   ORDER BY p."articleCount" DESC, e."canonicalName" ASC, e."id" ASC
   LIMIT :node_cap"""


def _bounded_edges_sql(also_keep: str = "") -> str:
    """Edges among the drawn nodes only, bounded again from both ends. `COUNT(*)` is the weight: a unique index makes one
    row per (pair, Article), so the count cannot disagree with the citations it counts."""
    return f"""
  WITH {CITED_SQL},
  pair AS MATERIALIZED (
    SELECT "entityAId" AS a, "entityBId" AS b, COUNT(*)::int AS w
      FROM cited
     WHERE "entityAId" = ANY(CAST(:ids AS uuid[])) AND "entityBId" = ANY(CAST(:ids AS uuid[]))
     GROUP BY 1, 2
  ),
  {both_ends_bound_sql(":edge_bound", also_keep)}
  SELECT p.a AS "entityAId", p.b AS "entityBId", p.w AS "weight"
    FROM pair p JOIN kept k ON k.a = p.a AND k.b = p.b
   ORDER BY p.w DESC, p.a ASC, p.b ASC"""


EDGES_SQL = _bounded_edges_sql()
NEIGHBOURHOOD_EDGES_SQL = _bounded_edges_sql(' OR "self" = CAST(:focus AS uuid)')

# The corpus statement's facts, measured over every eligible edge rather than the drawn ones.
SUBSTRATE_SQL = f"""
  SELECT (SELECT COUNT(*)::int FROM "entities"
           WHERE "normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})) AS "entityCount",
         COUNT(DISTINCT e."articleId")::int AS "articleCount",
         MIN(a."publishedAt") AS "from",
         MAX(a."publishedAt") AS "to"
    FROM "entity_edges" e
    JOIN "entities" ea ON ea."id" = e."entityAId"
    JOIN "entities" eb ON eb."id" = e."entityBId"
    JOIN "articles" a ON a."id" = e."articleId"
   WHERE ea."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})
     AND eb."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})"""

# The profile. `span` is one row whatever the facet leaves, so a focus whose every co-mention has rolled out of the window
# reads as a count of zero and a null window. The `WHERE` is the existence check for the whole page.
FOCUS_SQL = f"""
  WITH {CITED_SQL},
  own AS (
    SELECT DISTINCT "articleId" FROM cited WHERE "entityAId" = CAST(:focus AS uuid) OR "entityBId" = CAST(:focus AS uuid)
  ),
  span AS (
    SELECT COUNT(*)::int AS "articleCount",
           MIN(a."publishedAt") AS "from",
           MAX(a."publishedAt") AS "to"
      FROM own JOIN "articles" a ON a."id" = own."articleId"
  )
  SELECT e."id", e."kind", e."canonicalName",
         span."articleCount", span."from", span."to",
         COALESCE((
           SELECT array_agg(al."normalizedName" ORDER BY al."normalizedName")
             FROM "entity_aliases" al
            WHERE al."kind" = e."kind"
              AND al."featureKey" = COALESCE(e."featureId", '')
              AND al."targetNormalizedName" = e."normalizedName"
         ), '{{}}') AS "aliases"
    FROM "entities" e CROSS JOIN span
   WHERE e."id" = CAST(:focus AS uuid)
     AND e."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})"""

# One hop out, strongest tie first, with the count of the whole hop beside it (`COUNT(*) OVER ()` runs before the LIMIT).
NEIGHBOURS_SQL = f"""
  WITH {CITED_SQL}, {PRESENCE_SQL},
  tie AS (
    SELECT CASE WHEN "entityAId" = CAST(:focus AS uuid) THEN "entityBId" ELSE "entityAId" END AS "entityId",
           COUNT(*)::int AS w
      FROM cited
     WHERE "entityAId" = CAST(:focus AS uuid) OR "entityBId" = CAST(:focus AS uuid)
     GROUP BY 1
  )
  SELECT e."id", e."kind", e."canonicalName", p."articleCount",
         (COUNT(*) OVER ())::int AS "neighbourCount"
    FROM tie t
    JOIN "entities" e ON e."id" = t."entityId"
    JOIN presence p ON p."entityId" = t."entityId"
   ORDER BY t.w DESC, p."articleCount" DESC, e."canonicalName" ASC, e."id" ASC
   LIMIT :neighbour_cap"""

# The one statement that deliberately does NOT take the Theme in force: the facet vocabulary is computed over the focus's
# whole reporting, so narrowing to one Theme never dead-ends on its first click.
THEMES_SQL = f"""
  WITH own AS (
    SELECT DISTINCT ee."articleId"
      FROM "entity_edges" ee
      JOIN "entities" ea ON ea."id" = ee."entityAId"
      JOIN "entities" eb ON eb."id" = ee."entityBId"
     WHERE (ee."entityAId" = CAST(:focus AS uuid) OR ee."entityBId" = CAST(:focus AS uuid))
       AND ea."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})
       AND eb."normalizedName" <> ALL({GRAPH_EXCLUDED_NAMES_SQL})
  )
  SELECT ga."surfaceName" AS "theme", COUNT(DISTINCT ga."articleId")::int AS "articleCount"
    FROM own
    JOIN "gkg_annotations" ga ON ga."articleId" = own."articleId" AND ga."kind" = 'theme'
   GROUP BY 1
   ORDER BY "articleCount" DESC, "theme" ASC
   LIMIT :theme_cap"""

# `LEAST`/`GREATEST` rather than two predicates: a pair is stored ordered by id (`CHK_entity_edges_ordered`), and a reader
# arrives from whichever end of the line they clicked. A name paired with itself finds nothing, which is right.
CITATIONS_SQL = f"""
  WITH {CITED_SQL},
  evidence AS (
    SELECT "articleId" FROM cited
     WHERE "entityAId" = LEAST(CAST(:a AS uuid), CAST(:b AS uuid))
       AND "entityBId" = GREATEST(CAST(:a AS uuid), CAST(:b AS uuid))
  )
  SELECT a."id", a."title", a."url", a."publishedAt", a."analysisTextMode",
         p."id" AS "publisherId", p."name" AS "publisherName", p."domain" AS "publisherDomain",
         s."id" AS "storyId", s."slug" AS "storySlug", s."title" AS "storyTitle",
         (COUNT(*) OVER ())::int AS "weight"
    FROM evidence
    JOIN "articles" a ON a."id" = evidence."articleId"
    JOIN "publishers" p ON p."id" = a."publisherId"
    LEFT JOIN "stories" s ON s."id" = a."storyId" AND {accepted_membership_sql("a")}
   ORDER BY a."publishedAt" DESC, a."id" ASC
   LIMIT :citation_cap"""


def _snapshot(session: Session) -> Connection:
    """One REPEATABLE READ snapshot for every statement of a read: the hourly pass rebuilds the whole graph in one
    transaction, and under READ COMMITTED each statement would take its own snapshot and could pair nodes counted before
    that commit with edges selected after it. Read-only, so it cannot fail with a serialization error.

    The request's session has already begun a READ COMMITTED transaction (`current_user` read the user), and an isolation
    level cannot change mid-transaction; ending it also frees its connection for this one, so a request holds a single
    pooled connection, not two."""
    session.rollback()
    return session.connection(execution_options={"isolation_level": "REPEATABLE READ"})


def _node(row: Any) -> dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "canonicalName": row.canonicalName, "articleCount": row.articleCount}


def _edge(row: Any) -> dict[str, Any]:
    return {"entityAId": row.entityAId, "entityBId": row.entityBId, "weight": row.weight}


def load_graph_view(session: Session, settings: Settings) -> dict[str, Any]:
    # `None` for the facet throughout: the global view is every reader's one shared picture.
    conn = _snapshot(session)
    nodes = [_node(row) for row in conn.execute(text(NODES_SQL), {"theme": None, "node_cap": settings.graph_view_nodes})]
    substrate = conn.execute(text(SUBSTRATE_SQL)).one()
    edges = (
        [_edge(row) for row in conn.execute(text(EDGES_SQL), {"theme": None, "ids": [str(n["id"]) for n in nodes], "edge_bound": settings.graph_view_edges_per_entity})]
        if nodes
        else []
    )
    return {
        "retainedDays": GDELT_RETENTION_DAYS,
        "promotionFloor": settings.graph_entity_promotion_floor,
        "entityCount": substrate.entityCount,
        "articleCount": substrate.articleCount,
        "from": substrate._mapping["from"],
        "to": substrate.to,
        "nodes": nodes,
        "edges": edges,
    }


def load_entity_neighbourhood(session: Session, entity_id: str, theme: str | None, settings: Settings) -> dict[str, Any] | None:
    """One Entity's neighbourhood, or None where the graph no longer holds that name (the route answers 404)."""
    conn = _snapshot(session)
    focus = conn.execute(text(FOCUS_SQL), {"theme": theme, "focus": entity_id}).first()
    if focus is None:
        return None
    neighbours = conn.execute(text(NEIGHBOURS_SQL), {"theme": theme, "focus": entity_id, "neighbour_cap": settings.graph_view_nodes - 1}).all()
    themes = conn.execute(text(THEMES_SQL), {"focus": entity_id, "theme_cap": settings.graph_view_theme_facets}).all()
    # The focus is a node like any other, drawn from the profile so its size means what every other node's size means.
    nodes = [_node(focus), *(_node(row) for row in neighbours)]
    edges = (
        [
            _edge(row)
            for row in conn.execute(
                text(NEIGHBOURHOOD_EDGES_SQL),
                {"theme": theme, "ids": [str(n["id"]) for n in nodes], "edge_bound": settings.graph_view_edges_per_entity, "focus": entity_id},
            )
        ]
        if neighbours
        else []
    )
    return {
        "retainedDays": GDELT_RETENTION_DAYS,
        "promotionFloor": settings.graph_entity_promotion_floor,
        "depth": NEIGHBOURHOOD_DEPTH,
        "focus": {
            "id": focus.id,
            "kind": focus.kind,
            "canonicalName": focus.canonicalName,
            "articleCount": focus.articleCount,
            "from": focus._mapping["from"],
            "to": focus.to,
            "aliases": list(focus.aliases),
        },
        "theme": theme,
        "themes": [{"theme": row.theme, "articleCount": row.articleCount} for row in themes],
        "neighbourCount": neighbours[0].neighbourCount if neighbours else 0,
        "nodes": nodes,
        "edges": edges,
    }


def load_edge_citations(session: Session, entity_a_id: str, entity_b_id: str, theme: str | None, settings: Settings) -> dict[str, Any] | None:
    """The Articles one edge was observed in, newest first, metadata only (`to_public_article` leaves out the body, and so
    does this projection). None where the graph holds no edge for the pair: an empty list would assert a co-mention that
    was never reported. One statement, so its snapshot is its own and the session's default level will do."""
    rows = session.execute(
        text(CITATIONS_SQL), {"theme": theme, "a": entity_a_id, "b": entity_b_id, "citation_cap": settings.graph_view_edge_citations}
    ).all()
    if not rows:
        return None
    return {
        "weight": rows[0].weight,
        "citations": [
            {
                "id": row.id,
                "title": row.title,
                "url": row.url,
                "publishedAt": row.publishedAt,
                "analysisTextMode": row.analysisTextMode,
                "publisher": {"id": row.publisherId, "name": row.publisherName, "domain": row.publisherDomain},
                # Null together or set together (one LEFT JOIN's row). Membership labels the citation, never filters it.
                "story": {"id": row.storyId, "slug": row.storySlug, "title": row.storyTitle} if row.storyId and row.storySlug and row.storyTitle else None,
            }
            for row in rows
        ],
    }


# The reporting behind one side of a merge proposal (#67), read here and not beside the route it serves: AGENTS.md's membership
# invariant exempts *this seam*, not a route asking the graph the same question in a query of its own. Membership LABELS a
# citation, never filters one: a reviewer's evidence is mostly firehose reporting. Newest first, `id` breaking ties.
PROPOSAL_CITATIONS_SQL = f"""
  SELECT ranked."entityId", ranked."id", ranked."title", ranked."url", ranked."publishedAt",
         ranked."storyId", ranked."storySlug", ranked."storyTitle"
    FROM (
      SELECT cite."entityId", a."id", a."title", a."url", a."publishedAt",
             s."id" AS "storyId", s."slug" AS "storySlug", s."title" AS "storyTitle",
             ROW_NUMBER() OVER (PARTITION BY cite."entityId"
                                ORDER BY a."publishedAt" DESC, a."id") AS "rank"
        FROM (
          SELECT "entityAId" AS "entityId", "articleId" FROM "entity_edges"
           WHERE "entityAId" = ANY(CAST(:ids AS uuid[]))
          UNION
          SELECT "entityBId", "articleId" FROM "entity_edges"
           WHERE "entityBId" = ANY(CAST(:ids AS uuid[]))
        ) cite
        JOIN "articles" a ON a."id" = cite."articleId"
        LEFT JOIN "stories" s ON s."id" = a."storyId" AND {accepted_membership_sql("a")}
    ) ranked
   WHERE ranked."rank" <= :sample"""


def load_proposal_citations(session: Session, entity_ids: list[Any]) -> dict[Any, list[dict[str, Any]]]:
    """Keyed by Entity id (as the database returns it, `uuid.UUID`), so a caller asking about both sides of every proposal on a
    page makes one query rather than one per side."""
    by_entity: dict[Any, list[dict[str, Any]]] = {}
    if not entity_ids:
        return by_entity
    for row in session.execute(text(PROPOSAL_CITATIONS_SQL), {"ids": [str(i) for i in entity_ids], "sample": PROPOSAL_SAMPLE_ARTICLES}):
        by_entity.setdefault(row.entityId, []).append({
            "id": row.id, "title": row.title, "url": row.url, "publishedAt": row.publishedAt,
            "story": {"id": row.storyId, "slug": row.storySlug, "title": row.storyTitle} if row.storyId and row.storySlug and row.storyTitle else None,
        })
    return by_entity
