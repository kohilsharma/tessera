import { AppDataSource } from "../data-source";
import { ACCEPTED_ASSIGNMENT } from "../lib/storyMembership";
import { dailySeriesResult, quote, quoteResult } from "./index";
import { relativeStrengthIndex, simpleMovingAverage, volatility } from "./indicators";

export type StoryMarket = {
  entity: { id: string; canonicalName: string; ticker: string };
  quote: NonNullable<Awaited<ReturnType<typeof quote>>>;
  indicators: {
    sma50: number | null;
    rsi14: number | null;
    volatility: number | null;
  };
  series: NonNullable<Awaited<ReturnType<typeof dailySeriesResult>>["value"]>;
};

export type StoryMarketResult = {
  market: StoryMarket[] | null;
  status: "ready" | "empty" | "unavailable";
  total: number;
};

type MarketEntity = { id: string; canonicalName: string; ticker: string; total: number };

// The normalized form both surface names and titles are folded onto before they
// are compared: the same normalization `CURATED_TICKERS` and graph resolution
// key on, so an annotation's "Apple Inc" and a headline's "apple inc" are one
// name and never a raw string compare.
const normalized = (expression: string) => `btrim(regexp_replace(lower(${expression}), '[^[:alnum:]]+', ' ', 'g'))`;

// The join every ticker question asks: an accepted member Article's GKG
// organization annotation, resolved through the alias fold to an Entity that
// carries a Ticker. One string because three surfaces ask it — the Story panel
// ranks by it below, search narrows by it, and the watchlist counts through it —
// and a second copy is how "a Story resolves to a Ticker" starts meaning
// different things on different pages. Split at the WHERE so a caller can add
// its own join before the conditions (the watchlist's stories join).
const RESOLVED_TICKER_FROM = `
  FROM "gkg_annotations" ts_ga
  JOIN "articles" ts_a ON ts_a."id" = ts_ga."articleId"
  LEFT JOIN "entity_aliases" ts_al
         ON ts_al."kind" = 'organization'
        AND ts_al."normalizedName" = ${normalized(`ts_ga."surfaceName"`)}
        AND ts_al."featureKey" = ''
  JOIN "entities" ts_e
        ON ts_e."kind" = 'organization'
       AND ts_e."normalizedName" = COALESCE(ts_al."targetNormalizedName", ${normalized(`ts_ga."surfaceName"`)})
       AND ts_e."ticker" IS NOT NULL
`;
// The WHERE half on its own for the one caller that adds its own join (the
// watchlist's stories join) before the conditions.
const RESOLVED_TICKER_WHERE = `
 WHERE ts_ga."kind" = 'organization'
   AND ts_a."storyAssignmentStatus" = '${ACCEPTED_ASSIGNMENT}'
`;

const RESOLVED_TICKER_JOIN = `
${RESOLVED_TICKER_FROM}
${RESOLVED_TICKER_WHERE}
`;

// The Story ids whose accepted members resolve to one Ticker. A filter fragment
// rather than a function: the caller binds the parameter position and the
// column it tests against, which is all that differs between them.
export function tickerStoryIdsFilter(tickerParam: string): string {
  return `(SELECT DISTINCT ts_a."storyId" ${RESOLVED_TICKER_JOIN}
             AND ts_a."storyId" IS NOT NULL
             AND ts_e."ticker" = ${tickerParam})`;
}

export type TickerStoryStats = { storyCount: number; lastUpdatedAt: Date | null };

// How much reporting currently stands behind each tracked Ticker: the Stories it
// resolves to, and when the newest of them last changed membership. The
// watchlist's freshness number (#92, chapter 06) — `lastUpdatedAt` rather than
// `lastSeenAt`, because a Story that accepted a member an hour ago is current
// however old its newest headline is.
export async function tickerStoryStats(tickers: string[]): Promise<Map<string, TickerStoryStats>> {
  if (tickers.length === 0) return new Map();
  const rows: { ticker: string; storyCount: number; lastUpdatedAt: Date | null }[] = await AppDataSource.query(
    `SELECT ts_e."ticker", COUNT(DISTINCT ts_a."storyId")::int AS "storyCount", MAX(st."lastUpdatedAt") AS "lastUpdatedAt"
       ${RESOLVED_TICKER_FROM}
       JOIN "stories" st ON st."id" = ts_a."storyId"
      ${RESOLVED_TICKER_WHERE}
        AND ts_e."ticker" = ANY($1)
      GROUP BY ts_e."ticker"`,
    [tickers],
  );
  return new Map(rows.map((row) => [row.ticker, { storyCount: Number(row.storyCount), lastUpdatedAt: row.lastUpdatedAt }]));
}

// Organizations are joined through the same accepted Story membership as every
// reader surface. An alias fold keeps a merged GKG name attached to its survivor.
//
// Which of those organizations the panel is *about* is an ordering question, and
// the order is: a member Article's title names it (through the entity's
// canonical name or any of its aliases, on the shared normalization) above one
// it is only mentioned in; then by mentions, an annotation row being one
// occurrence; then alphabetically, so the result is stable. The title rule is
// what fixes the "Google shown for an Apple story" defect: GKG annotations land
// on `metadata_only` rows where the title is essentially all there is, so a
// title match is strong evidence here even though it would be weak elsewhere.
// The Story's own title is deliberately never read — it is model-written at
// creation and may name no company at all; the member Articles' titles are the
// reporting.
export async function loadStoryMarket(storyId: string): Promise<StoryMarketResult> {
  const entities = (await AppDataSource.query(
    `WITH resolved AS (
       SELECT ts_a."id" AS "articleId",
              ${normalized(`ts_a."title"`)} AS "title",
              ts_e."id" AS "entityId", ts_e."canonicalName", ts_e."ticker",
              ts_e."normalizedName" AS "entityName"
         ${RESOLVED_TICKER_JOIN}
          AND ts_a."storyId" = $1
     ),
     entity_names AS (
       -- Every name the reporting might call this entity by: its canonical name
       -- plus the aliases resolution folded into it, both already normalized.
       -- Keyed on the entity's normalized name — the key entity_aliases uses —
       -- rather than on its id.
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
      LIMIT 8`,
    [storyId],
  )) as (MarketEntity & { mentions: number; titleMentions: number })[];

  if (entities.length === 0) return { market: null, status: "empty", total: 0 };

  const results = await Promise.all(
    entities.map(async (entity) => {
      const [marketQuote, series] = await Promise.all([quoteResult(entity.ticker), dailySeriesResult(entity.ticker)]);
      if (marketQuote.status === "unavailable" || series.status === "unavailable") {
        return { panel: null, unavailable: true };
      }
      if (!marketQuote.value || !series.value) return { panel: null, unavailable: false };
      const closes = series.value.map((bar) => bar.adjClose);
      return {
        panel: {
          entity: { id: entity.id, canonicalName: entity.canonicalName, ticker: entity.ticker },
          quote: marketQuote.value,
          indicators: {
            sma50: simpleMovingAverage(closes, 50),
            rsi14: relativeStrengthIndex(closes, 14),
            volatility: volatility(closes),
          },
          series: series.value,
        } satisfies StoryMarket,
        unavailable: false,
      };
    }),
  );
  const market = results.flatMap(({ panel }) => (panel ? [panel] : []));
  return {
    market: market.length > 0 ? market : null,
    status: market.length > 0 ? "ready" : results.some(({ unavailable }) => unavailable) ? "unavailable" : "empty",
    total: entities[0].total,
  };
}
