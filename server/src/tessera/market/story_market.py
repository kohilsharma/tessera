"""Port of `backend/src/market/storyMarket.ts`: the resolved-Ticker relation three surfaces ask (the Story panel ranks by it,
search narrows by it, the watchlist counts through it), and the Story market panel.

One relation, because a second copy is how "a Story resolves to a Ticker" starts meaning different things on different pages.
Organizations are joined through the same accepted Story membership as every reader surface.
"""

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.lib.cache import Cache
from tessera.lib.story_membership import accepted_membership_sql
from tessera.market.indicators import relative_strength_index, simple_moving_average, volatility
from tessera.market.service import daily_series_result, quote_result
from tessera.market.tickers import CURATED_TICKERS


def _normalized(expression: str) -> str:
    return f"btrim(regexp_replace(lower({expression}), '[^[:alnum:]]+', ' ', 'g'))"


_CURATED_NAMES = ", ".join(f"('{name}', '{ticker}')" for name, ticker in CURATED_TICKERS.items())

# One row per time an accepted member names an Entity that carries a Ticker: a GKG organization annotation, through the alias fold,
# or a curated name in the Article's own headline. GDELT annotates only some of the RSS reporting, so without the headline a Story
# can be about Nvidia and resolve to nothing. An all-lower-case match is the ordinary word ("US intel"), not the company.
# shortcut: a headline can name a company's product or a namesake ("found in a Tesla"), and a company GDELT has not named yet has no
# Entity to resolve to. Upgrade to an entity linker if wrong or missing panels show up often.
RESOLVED_TICKERS = f"""(
  SELECT ts_a."id" AS "articleId", ts_a."storyId", ts_a."title", ts_e."id" AS "entityId", ts_e."canonicalName", ts_e."normalizedName",
         ts_e."ticker"::text AS "ticker", false AS "fromHeadline"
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
   WHERE ts_ga."kind" = 'organization' AND ts_a."storyId" IS NOT NULL AND {accepted_membership_sql("ts_a")}
  UNION ALL
  SELECT ts_a."id", ts_a."storyId", ts_a."title", ts_e."id", ts_e."canonicalName", ts_e."normalizedName", ts_e."ticker", true
    FROM "articles" ts_a
   CROSS JOIN LATERAL (SELECT ' ' || regexp_replace(ts_a."title", '[^[:alnum:]]+', ' ', 'g') || ' ' AS "words" OFFSET 0) ts_t
    JOIN (
         SELECT DISTINCT ON (n."ticker", n."name") n."ticker", n."name", e."id", e."canonicalName", e."normalizedName"
           FROM (VALUES {_CURATED_NAMES}) n("name", "ticker")
           JOIN "entities" e ON e."kind" = 'organization' AND e."ticker" = n."ticker"
          ORDER BY n."ticker", n."name", (e."normalizedName" = n."name") DESC, e."normalizedName"
       ) ts_e
          ON position(' ' || ts_e."name" || ' ' IN lower(ts_t."words")) > 0
         AND position(' ' || ts_e."name" || ' ' IN ts_t."words") = 0
   WHERE ts_a."storyId" IS NOT NULL AND {accepted_membership_sql("ts_a")}
)"""


def ticker_story_ids_filter(ticker_param: str) -> str:
    """The Story ids whose accepted members resolve to one Ticker; `ticker_param` is the bound parameter."""
    return f"""(SELECT ts."storyId" FROM {RESOLVED_TICKERS} ts WHERE ts."ticker" = {ticker_param})"""


def ticker_story_stats(session: Session, tickers: list[str]) -> dict[str, dict[str, Any]]:
    """How much reporting stands behind each tracked Ticker: the Stories it resolves to, and when the newest last changed
    membership. `lastUpdatedAt` rather than `lastSeenAt`: a Story that accepted a member an hour ago is current however old its
    newest headline is."""
    if not tickers:
        return {}
    rows = session.execute(text(f"""
        SELECT ts."ticker", COUNT(DISTINCT ts."storyId")::int AS "storyCount", MAX(st."lastUpdatedAt") AS "lastUpdatedAt"
          FROM {RESOLVED_TICKERS} ts
          JOIN "stories" st ON st."id" = ts."storyId"
         WHERE ts."ticker" = ANY(:tickers)
         GROUP BY ts."ticker"
    """), {"tickers": tickers}).mappings().all()
    return {row["ticker"]: {"storyCount": row["storyCount"], "lastUpdatedAt": row["lastUpdatedAt"]} for row in rows}


# Which organizations the panel is about is an ordering question: a Ticker a member Article's title names (through a curated name, or
# the entity's canonical name or any alias, on the shared normalization) above one it is only mentioned in; then mentions (an
# annotation row is one occurrence); then alphabetically, so the result is stable. The Story's own title is never read: it is
# model-written at creation and may name no company at all. An Entity only a headline names is dropped when its Ticker is already here.
STORY_ENTITIES_SQL = f"""
    WITH resolved AS (
      SELECT ts.*, {_normalized('ts."title"')} AS "titleWords" FROM {RESOLVED_TICKERS} ts WHERE ts."storyId" = :story_id
    ),
    entity_names AS (
      -- Every name the reporting might call this entity by, keyed on its normalized name (the key entity_aliases uses).
      SELECT DISTINCT "normalizedName" AS "entityKey", "normalizedName" AS "name" FROM resolved
      UNION
      SELECT al."targetNormalizedName" AS "entityKey", al."normalizedName" AS "name"
        FROM "entity_aliases" al
       WHERE al."kind" = 'organization' AND al."featureKey" = ''
         AND al."targetNormalizedName" IN (SELECT "normalizedName" FROM resolved)
    ),
    counted AS (
      SELECT r."entityId" AS "id", r."canonicalName", r."ticker",
             COUNT(*) FILTER (WHERE NOT r."fromHeadline")::int AS "mentions",
             bool_or(r."fromHeadline" OR EXISTS (
               SELECT 1 FROM entity_names n
                WHERE n."entityKey" = r."normalizedName"
                  AND position(' ' || n."name" || ' ' IN ' ' || r."titleWords" || ' ') > 0
             )) AS "titled"
        FROM resolved r
       GROUP BY r."entityId", r."canonicalName", r."ticker"
    ),
    ranked AS (
      SELECT "id", "canonicalName", "ticker", "mentions",
             bool_or("titled") OVER (PARTITION BY "ticker") AS "titled",
             ROW_NUMBER() OVER (PARTITION BY "ticker" ORDER BY "mentions" DESC, "canonicalName") AS "place"
        FROM counted
    )
    SELECT ranked.*, (COUNT(*) OVER ())::int AS "total"
      FROM ranked
     WHERE "mentions" > 0 OR "place" = 1
     ORDER BY "titled" DESC, "mentions" DESC, "canonicalName" ASC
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
