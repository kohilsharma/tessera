"""Port of `backend/src/market/storyMarket.ts`: the resolved-Ticker join three surfaces ask (the Story panel ranks by it,
search narrows by it, the watchlist counts through it), and the Story market panel.

One join, because a second copy is how "a Story resolves to a Ticker" starts meaning different things on different pages.
Organizations are joined through the same accepted Story membership as every reader surface.
"""

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.lib.cache import Cache
from tessera.lib.story_membership import accepted_membership_sql
from tessera.market.indicators import relative_strength_index, simple_moving_average, volatility
from tessera.market.provider import normalize_ticker  # noqa: F401  (search imports it from here)
from tessera.market.service import daily_series_result, quote_result


def _normalized(expression: str) -> str:
    return f"btrim(regexp_replace(lower({expression}), '[^[:alnum:]]+', ' ', 'g'))"


# An accepted member's GKG organization annotation, through the alias fold, to an Entity that carries a Ticker. Split at the
# WHERE so the watchlist can add its own join (stories) before the conditions.
RESOLVED_TICKER_FROM = f"""
  FROM "gkg_annotations" ts_ga
  JOIN "articles" ts_a ON ts_a."id" = ts_ga."articleId"
  LEFT JOIN "entity_aliases" ts_al
         ON ts_al."kind" = 'organization'
        AND ts_al."normalizedName" = {_normalized('ts_ga."surfaceName"')}
        AND ts_al."featureKey" = ''
  JOIN "entities" ts_e
        ON ts_e."kind" = 'organization'
       AND ts_e."normalizedName" = COALESCE(ts_al."targetNormalizedName", {_normalized('ts_ga."surfaceName"')})
       AND ts_e."ticker" IS NOT NULL
"""
RESOLVED_TICKER_WHERE = f"""
 WHERE ts_ga."kind" = 'organization'
   AND {accepted_membership_sql("ts_a")}
"""
RESOLVED_TICKER_JOIN = RESOLVED_TICKER_FROM + RESOLVED_TICKER_WHERE


def ticker_story_ids_filter(ticker_param: str) -> str:
    """The Story ids whose accepted members resolve to one Ticker; `ticker_param` is the bound parameter."""
    return f"""(SELECT DISTINCT ts_a."storyId" {RESOLVED_TICKER_JOIN}
             AND ts_a."storyId" IS NOT NULL
             AND ts_e."ticker" = {ticker_param})"""


def ticker_story_stats(session: Session, tickers: list[str]) -> dict[str, dict[str, Any]]:
    """How much reporting stands behind each tracked Ticker: the Stories it resolves to, and when the newest last changed
    membership. `lastUpdatedAt` rather than `lastSeenAt`: a Story that accepted a member an hour ago is current however old its
    newest headline is."""
    if not tickers:
        return {}
    rows = session.execute(text(f"""
        SELECT ts_e."ticker", COUNT(DISTINCT ts_a."storyId")::int AS "storyCount", MAX(st."lastUpdatedAt") AS "lastUpdatedAt"
          {RESOLVED_TICKER_FROM}
          JOIN "stories" st ON st."id" = ts_a."storyId"
         {RESOLVED_TICKER_WHERE}
           AND ts_e."ticker" = ANY(:tickers)
         GROUP BY ts_e."ticker"
    """), {"tickers": tickers}).mappings().all()
    return {row["ticker"]: {"storyCount": row["storyCount"], "lastUpdatedAt": row["lastUpdatedAt"]} for row in rows}


# Which organizations the panel is about is an ordering question: a member Article's title naming it (through the entity's
# canonical name or any alias, on the shared normalization) above one it is only mentioned in; then mentions (an annotation row
# is one occurrence); then alphabetically, so the result is stable. The Story's own title is never read: it is model-written at
# creation and may name no company at all.
STORY_ENTITIES_SQL = f"""
    WITH resolved AS (
      SELECT ts_a."id" AS "articleId",
             {_normalized('ts_a."title"')} AS "title",
             ts_e."id" AS "entityId", ts_e."canonicalName", ts_e."ticker",
             ts_e."normalizedName" AS "entityName"
        {RESOLVED_TICKER_JOIN}
         AND ts_a."storyId" = :story_id
    ),
    entity_names AS (
      -- Every name the reporting might call this entity by, keyed on its normalized name (the key entity_aliases uses).
      SELECT DISTINCT "entityName" AS "entityKey", "entityName" AS "name" FROM resolved
      UNION
      SELECT al."targetNormalizedName" AS "entityKey", al."normalizedName" AS "name"
        FROM "entity_aliases" al
       WHERE al."kind" = 'organization' AND al."featureKey" = ''
         AND al."targetNormalizedName" IN (SELECT "entityName" FROM resolved)
    ),
    ranked AS (
      SELECT r."entityId" AS "id", r."canonicalName", r."ticker",
             COUNT(*)::int AS "mentions",
             COUNT(*) FILTER (WHERE EXISTS (
               SELECT 1 FROM entity_names n
                WHERE n."entityKey" = r."entityName"
                  AND position(' ' || n."name" || ' ' IN ' ' || r."title" || ' ') > 0
             ))::int AS "titleMentions"
        FROM resolved r
       GROUP BY r."entityId", r."canonicalName", r."ticker"
    )
    SELECT ranked.*, (SELECT COUNT(*)::int FROM ranked) AS "total"
      FROM ranked
     ORDER BY ("titleMentions" > 0) DESC, "mentions" DESC, "canonicalName" ASC
     LIMIT 8
"""


def load_story_market(session: Session, cache: Cache, settings, story_id: str) -> dict[str, Any]:
    entities = session.execute(text(STORY_ENTITIES_SQL), {"story_id": story_id}).mappings().all()
    if not entities:
        return {"market": None, "status": "empty", "total": 0}
    panels: list[dict[str, Any]] = []
    unavailable = False
    # shortcut: one Ticker at a time (the reference fans out); at most 8 entities, cached for a minute. Upgrade to a thread
    # pool if a live provider's latency ever shows on the Story page.
    for entity in entities:
        quote_status, quote = quote_result(cache, settings, entity["ticker"])
        series_status, series = daily_series_result(cache, settings, entity["ticker"])
        if quote_status == "unavailable" or series_status == "unavailable":
            unavailable = True
        elif quote and series:
            closes = [bar["adjClose"] for bar in series]
            panels.append({
                "entity": {"id": entity["id"], "canonicalName": entity["canonicalName"], "ticker": entity["ticker"]},
                "quote": quote,
                "indicators": {
                    "sma50": simple_moving_average(closes, 50), "rsi14": relative_strength_index(closes, 14), "volatility": volatility(closes),
                },
                "series": series,
            })
    return {
        "market": panels or None,
        "status": "ready" if panels else "unavailable" if unavailable else "empty",
        "total": entities[0]["total"],
    }
