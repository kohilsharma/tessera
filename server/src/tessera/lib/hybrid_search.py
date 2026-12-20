"""Port of `backend/src/lib/hybridSearch.ts`: lexical (tsvector) and semantic (pgvector cosine) ranks fused by RRF (ADR-0014).

The SQL is the reference's, with `$n` turned into named binds. Both signals join through accepted membership.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.embeddings import EmbeddingProvider, to_vector_literal
from tessera.lib.cache import Cache, ttl_from_env
from tessera.lib.list_query import JS_WHITESPACE
from tessera.lib.story_membership import accepted_membership_sql
from tessera.market.story_market import ticker_story_ids_filter

RRF_K = 60
SEMANTIC_CANDIDATE_POOL = 500  # shortcut (reference): ANN pool taken before the filters; widen once the corpus grows


@dataclass(frozen=True)
class SearchFilters:
    page: int
    page_size: int
    sort_by: str
    sort_dir: str
    category: str | None
    date_from: datetime | None
    date_to: datetime | None
    ticker: str | None


def embed_query_or_none(query_text: str, embedder: EmbeddingProvider, cache: Cache, model: str, ttl_raw: str) -> str | None:
    """ADR-0023: a failed embed costs the semantic signal, not the request. A failure is not cached.

    The key is this stack's own (`Cache` prefixes it), so it need not hash byte-for-byte like the reference's."""
    key = "query-embedding:v1:" + hashlib.sha256(f"{model}\n{query_text}".encode("utf-8", "surrogatepass")).hexdigest()
    cached = cache.get(key)
    if isinstance(cached, str):
        return cached
    try:
        literal = to_vector_literal(embedder.embed(query_text, "query"))
    except Exception as err:  # noqa: BLE001
        logging.getLogger("tessera").warning("[search] embedding failed, falling back to lexical-only results: %s", err)
        return None
    cache.set(key, literal, ttl_from_env(ttl_raw, 86_400))
    return literal


def embed_for_search(state, query_text: str) -> str | None:
    """The query vector for a request: the app's embedder and cache, keyed by the configured model (`mock` when none is set)."""
    settings = state.settings
    model = settings.embedding_model.strip() or "mock"
    return embed_query_or_none(query_text, state.embedder, state.cache, model, settings.search_embedding_cache_ttl_seconds)


def hybrid_search_article_ids(
    session: Session, query_text: str, filters: SearchFilters, query_vector: str | None, max_distance: float
) -> tuple[list[tuple[str, float]], int]:
    """`max_distance` is `SEARCH_SEMANTIC_MAX_DISTANCE`, the cosine-distance cutoff calibrated per embedding model."""
    sort_column = "score" if filters.sort_by == "relevance" else '"publishedAt"'
    sort_dir = "ASC" if filters.sort_dir == "asc" else "DESC"
    rows = session.execute(
        text(f"""
    WITH lexical AS (
      SELECT a.id, ROW_NUMBER() OVER (
        ORDER BY ts_rank(a."searchVector", query) + COALESCE(ts_rank(st."searchVector", query), 0) DESC, a."publishedAt" DESC, a.id ASC
      ) AS rank
      FROM articles a
      JOIN stories st ON st.id = a."storyId", plainto_tsquery('english', :q) AS query
      WHERE (CAST(:no_term AS bool) OR a."searchVector" @@ query OR st."searchVector" @@ query)
        AND {accepted_membership_sql("a")}
    ),
    semantic AS (
      SELECT id, ROW_NUMBER() OVER (ORDER BY distance, id ASC) AS rank
      FROM (
        SELECT id, embedding <=> CAST(:vec AS vector) AS distance
        FROM articles
        WHERE embedding IS NOT NULL AND {accepted_membership_sql("articles")} AND CAST(:vec AS vector) IS NOT NULL
        ORDER BY embedding <=> CAST(:vec AS vector)
        LIMIT {SEMANTIC_CANDIDATE_POOL}
      ) nn
      WHERE distance <= CAST(:max_distance AS float8)
    ),
    fused AS (
      SELECT COALESCE(l.id, s.id) AS "articleId",
             COALESCE(1.0 / ({RRF_K} + l.rank), 0) + COALESCE(1.0 / ({RRF_K} + s.rank), 0) AS score
      FROM lexical l
      FULL OUTER JOIN semantic s ON l.id = s.id
    ),
    filtered AS (
      SELECT f."articleId", f.score, a."publishedAt"
      FROM fused f
      JOIN articles a ON a.id = f."articleId"
      JOIN stories st ON st.id = a."storyId"
      WHERE (CAST(:category AS varchar) IS NULL OR st.category = :category)
        AND (CAST(:date_from AS timestamptz) IS NULL OR a."publishedAt" >= :date_from)
        AND (CAST(:date_to AS timestamptz) IS NULL OR a."publishedAt" <= :date_to)
        AND (CAST(:ticker AS varchar) IS NULL OR a."storyId" IN ({ticker_story_ids_filter(":ticker")}))
    )
    SELECT page."articleId", page.score, total.n AS "totalCount"
    FROM (SELECT COUNT(*) AS n FROM filtered) total
    LEFT JOIN LATERAL (
      SELECT * FROM filtered
      ORDER BY {sort_column} {sort_dir}, "articleId" ASC
      LIMIT :page_size OFFSET :offset
    ) page ON TRUE
    """),
        {
            "q": query_text,
            "vec": query_vector,
            "no_term": not query_text.strip(JS_WHITESPACE),
            "category": filters.category,
            "date_from": filters.date_from,
            "date_to": filters.date_to,
            "page_size": filters.page_size,
            "offset": (filters.page - 1) * filters.page_size,
            "ticker": filters.ticker,
            "max_distance": max_distance,
        },
    ).all()
    # `Number(score)`: Postgres numeric to the nearest double, which float(Decimal) also gives.
    hits = [(str(article_id), float(score)) for article_id, score, _ in rows if article_id is not None]
    return hits, int(rows[0][2])
