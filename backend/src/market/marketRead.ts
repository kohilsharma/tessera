import { createHash } from "node:crypto";
import { cacheGet, cacheSet, ttlFromEnv } from "../lib/cache";
import { parseModelObject } from "../lib/modelJson";
import { hasProhibitedInvestorLanguage } from "../generation/validate";
import { AppDataSource } from "../data-source";
import { Article } from "../entities/Article";
import { evidenceContentHash, evidenceFromArticles, freezeEvidence } from "../generation/evidence";
import { ACCEPTED_ASSIGNMENT } from "../lib/storyMembership";
import { isUuid } from "../lib/uuid";
import { createSynthesisProvider, synthesisProviderIdentity } from "../synthesis";
import { loadStoryMarket } from "./storyMarket";

type MarketReadInput = {
  storyId: string;
  reporting: {
    evidenceId: string;
    articleId: string;
    publisherName: string;
    title: string;
    excerpt: string;
    // Not read by the prompt — carried so the citation chip can label itself
    // `Publisher · 4 Sep` instead of by evidence id (chapter 04 item 1).
    publishedAt: Date;
  }[];
  markets: {
    ticker: string;
    canonicalName: string;
    price: number;
    change: number;
    changePercent: number;
    sma50: number | null;
    rsi14: number | null;
    volatility: number | null;
  }[];
};

// The completion budget. See SYNTHESIS_MAX_TOKENS in generation/config.ts: the read is
// short, but a reasoning model's working is billed against the same completion, so a
// ceiling sized for the answer alone never reaches it.
const MARKET_READ_MAX_TOKENS = Number(process.env.MARKET_READ_MAX_TOKENS ?? 2_000);

// Either the read, or the rule that refused it. Both are answers the Investor surface
// can render; neither is an error.
export type MarketReadOutcome = MarketRead | { refused: MarketReadRefusal } | { unavailable: "market_data" | "reporting" };
export type MarketReadRefusal =
  "unparseable_output" | "schema_violation" | "claim_without_citation" | "unknown_evidence_id" | "prohibited_investor_language";

export type MarketRead = {
  read: string;
  citations: string[];
  contentHash: string;
  provider: string;
  model: string;
  generatedAt: string;
  evidenceSetId: string;
  citationDetails: { evidenceId: string; articleId: string; title: string; publisherName: string; publishedAt: string }[];
};

export type MarketReadValidation =
  | { ok: true; read: string; citations: string[] }
  | { ok: false; code: MarketReadRefusal };

function normaliseCitation(value: string): string {
  return value.trim().replace(/^\[|\]$/g, "").trim().toUpperCase();
}

export function validateMarketRead(raw: string, evidence: Map<string, string>): MarketReadValidation {
  const parsed = parseModelObject(raw);
  if (!parsed) return { ok: false, code: "unparseable_output" };
  if (typeof parsed.read !== "string" || !parsed.read.trim()) return { ok: false, code: "schema_violation" };
  if (!Array.isArray(parsed.citations) || parsed.citations.some((id) => typeof id !== "string")) {
    return { ok: false, code: "schema_violation" };
  }
  const citations = [...new Set((parsed.citations as string[]).map(normaliseCitation))].filter(Boolean);
  if (citations.length === 0) return { ok: false, code: "claim_without_citation" };
  if (citations.some((id) => !evidence.has(id))) return { ok: false, code: "unknown_evidence_id" };
  const read = parsed.read.trim();
  if (hasProhibitedInvestorLanguage(read)) return { ok: false, code: "prohibited_investor_language" };
  if (/\b(?:caused|causes|led to|drives|drove|because of|due to)\b/i.test(read)) return { ok: false, code: "prohibited_investor_language" };
  return { ok: true, read, citations };
}

function promptFor(input: MarketReadInput): string {
  const reporting = input.reporting.map((row) =>
    `[${row.evidenceId}] ${row.publisherName} — "${row.title}"\n${row.excerpt}`,
  );
  const markets = input.markets.map((market) =>
    `${market.canonicalName} (${market.ticker}): price ${market.price.toFixed(2)}, ` +
    `day change ${market.change.toFixed(2)} (${market.changePercent.toFixed(2)}%), ` +
    `SMA-50 ${market.sma50 === null ? "unavailable" : market.sma50.toFixed(2)}, ` +
    `RSI-14 ${market.rsi14 === null ? "unavailable" : market.rsi14.toFixed(2)}, ` +
    `annualized volatility ${market.volatility === null ? "unavailable" : `${market.volatility.toFixed(2)}%`}`,
  );
  return [
    "Write one concise market read about this Story for an Investor.",
    "Describe what the reporting says and what the indicators show.",
    "Do not claim that the reporting caused a price move, and do not give advice, recommendations or price targets.",
    "Answer with JSON only: {\"read\": string, \"citations\": array of evidence ids}.",
    "Citations must refer to the reporting ids below.",
    "",
    "REPORTING",
    ...reporting,
    "",
    "INDICATORS",
    ...markets,
  ].join("\n");
}

// The cache key's numeric buckets. Bucketed before *hashing* only — the prompt
// still describes the real numbers, and the read served from cache was written
// from numbers within one bucket of the current ones.
function bucketedMarket(market: MarketReadInput["markets"][number]) {
  return {
    ticker: market.ticker,
    canonicalName: market.canonicalName,
    changePercent: Math.round(market.changePercent / 0.5) * 0.5,
    rsi14: market.rsi14 === null ? null : Math.round(market.rsi14 / 5) * 5,
    volatility: market.volatility === null ? null : Number(market.volatility.toPrecision(2)),
  };
}

// Quotes refresh every 60 seconds (MARKET_QUOTE_CACHE_TTL_SECONDS), so hashing
// the raw figures changed the key about once a minute and every reader opening
// the page paid for a fresh model call. A market read is a paragraph about what
// the reporting and the indicators each show; a price moving 0.2 percent does
// not change that paragraph, so price and day change are dropped from the hash
// entirely (change moves with price, so keeping it would reintroduce the miss),
// and the indicators are bucketed to the resolution a paragraph can tell apart.
// A move that crosses a bucket boundary is a move worth a fresh read. The
// reporting half stays unbucketed: new reporting genuinely invalidates a read.
function hashInput(input: MarketReadInput, evidenceHash: string, provider: string, model: string): string {
  return createHash("sha256")
    .update(JSON.stringify({
      input: { storyId: input.storyId, reporting: input.reporting, markets: input.markets.map(bucketedMarket) },
      evidenceHash,
      provider,
      model,
    }))
    .digest("hex");
}

type CachedMarketRead = Omit<MarketRead, "contentHash">;

function isCached(value: CachedMarketRead | null, input: MarketReadInput): value is CachedMarketRead {
  if (!value || !isUuid(value.evidenceSetId) || typeof value.generatedAt !== "string" ||
      !Number.isFinite(Date.parse(value.generatedAt)) || typeof value.provider !== "string" ||
      typeof value.model !== "string" || !Array.isArray(value.citationDetails)) return false;
  const validation = validateMarketRead(JSON.stringify(value), new Map(input.reporting.map((row) => [row.evidenceId, row.articleId])));
  return validation.ok && value.citations.length === validation.citations.length &&
    value.citations.every((id, index) => id === validation.citations[index]) &&
    value.citationDetails.length === validation.citations.length &&
    validation.citations.every((id) => {
      const row = input.reporting.find((row) => row.evidenceId === id)!;
      const detail = value.citationDetails.find((detail) => detail?.evidenceId === id);
      return detail?.articleId === row.articleId && detail.title === row.title &&
        detail.publisherName === row.publisherName && detail.publishedAt === row.publishedAt.toISOString();
    });
}

// Shorter than the frozen row's excerpt: the prompt carries indicators beside reporting.
const MARKET_READ_EXCERPT_CHARS = 900;

export async function generateMarketRead(storyId: string): Promise<MarketReadOutcome> {
  const market = await loadStoryMarket(storyId);
  if (!market.market?.length) return { unavailable: "market_data" };
  const articles = await AppDataSource.getRepository(Article).find({
    where: { storyId, storyAssignmentStatus: ACCEPTED_ASSIGNMENT },
    relations: { publisher: true },
    order: { publishedAt: "ASC", id: "ASC" },
    take: 8,
  });
  if (articles.length === 0) return { unavailable: "reporting" };
  const selected = evidenceFromArticles(articles, "centroid_rank");
  const input: MarketReadInput = {
    storyId,
    reporting: selected.map((row) => ({
      evidenceId: row.evidenceId,
      articleId: row.articleId,
      publisherName: row.publisherName,
      title: row.title,
      excerpt: row.analysisText.slice(0, MARKET_READ_EXCERPT_CHARS),
      publishedAt: row.publishedAt,
    })),
    markets: market.market.map(({ entity, quote, indicators }) => ({
      ticker: entity.ticker,
      canonicalName: entity.canonicalName,
      price: quote.price,
      change: quote.change,
      changePercent: quote.changePercent,
      ...indicators,
    })),
  };
  const identity = synthesisProviderIdentity();
  const contentHash = hashInput(input, evidenceContentHash(selected), identity.provider, identity.model);
  const key = `tessera:market-read:v2:${contentHash}`;
  const cached = await cacheGet<CachedMarketRead>(key);
  if (isCached(cached, input)) return { ...cached, contentHash };

  const evidenceSet = await freezeEvidence(storyId, selected);
  const provider = createSynthesisProvider();
  const raw = await provider.complete({
    task: "market_read",
    system: "You write evidence-grounded market intelligence without financial advice.",
    prompt: promptFor(input),
    json: true,
    // A short read, but the budget has to cover the reasoning ahead of it — see
    // SYNTHESIS_MAX_TOKENS. At 500 a thinking model never reached its own JSON.
    maxTokens: MARKET_READ_MAX_TOKENS,
  });
  const validation = validateMarketRead(raw, new Map(input.reporting.map((row) => [row.evidenceId, row.articleId])));
  // A refusal is an answer, not a fault: the guard did its job, and the caller needs to
  // be told which rule stopped the read rather than being handed a 500 that says the
  // server broke. Nothing is cached — a refusal must not become the stored answer.
  if (!validation.ok) return { refused: validation.code };
  const result: MarketRead = {
    ...validation,
    contentHash,
    provider: identity.provider,
    model: identity.model,
    generatedAt: new Date().toISOString(),
    evidenceSetId: evidenceSet.id,
    citationDetails: input.reporting.filter((row) => validation.citations.includes(row.evidenceId)).map((row) => ({ evidenceId: row.evidenceId, articleId: row.articleId, title: row.title, publisherName: row.publisherName, publishedAt: row.publishedAt.toISOString() })),
  };
  await cacheSet<CachedMarketRead>(key, result, ttlFromEnv("MARKET_READ_CACHE_TTL_SECONDS", 3_600));
  return result;
}
