"""The parts of `backend/src/market/{storyMarket,MarketProvider}.ts` search needs: the Ticker shape and the
resolved-Ticker join. The Story market panel itself is S01-16's.
"""

import re

from tessera.lib.list_query import JS_WHITESPACE
from tessera.lib.story_membership import ACCEPTED_ASSIGNMENT

TICKER = re.compile(r"[A-Z][A-Z0-9]{0,6}(?:[.\-][A-Z]{1,3})?")


def normalize_ticker(ticker: str) -> str | None:
    upper = ticker.strip(JS_WHITESPACE).upper()
    return upper if TICKER.fullmatch(upper) else None


def _normalized(expression: str) -> str:
    return f"btrim(regexp_replace(lower({expression}), '[^[:alnum:]]+', ' ', 'g'))"


# Copied from the reference: an accepted member's GKG organization annotation, through the alias fold, to an
# Entity that carries a Ticker.
RESOLVED_TICKER_JOIN = f"""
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
 WHERE ts_ga."kind" = 'organization'
   AND ts_a."storyAssignmentStatus" = '{ACCEPTED_ASSIGNMENT}'
"""


def ticker_story_ids_filter(ticker_param: str) -> str:
    """The Story ids whose accepted members resolve to one Ticker; `ticker_param` is the bound parameter."""
    return f"""(SELECT DISTINCT ts_a."storyId" {RESOLVED_TICKER_JOIN}
             AND ts_a."storyId" IS NOT NULL
             AND ts_e."ticker" = {ticker_param})"""
