import { clearRoleHint, endClerkSession, getSessionToken } from "@/lib/session";
import type { ColorMode } from "@/lib/theme";

// The one fetch layer, ported from frontend/src/api/client.ts (S01-04). Every path is
// same-origin /api/v1; next.config.ts rewrites it to FastAPI. Only the shared plumbing
// and the calls the first two pages make are here: each page ticket adds its own
// endpoints beside them, through getJson / getJsonOrNull / sendJson, so the
// error-to-ApiError mapping stays in one place.

export type HealthResponse = {
  status: "ok" | "error";
  db: "ok" | "error";
  timestamp: string;
};

async function parseErrorMessage(res: Response, whenUnreadable: string): Promise<string> {
  try {
    const body = await res.json();
    return typeof body?.error === "string" ? body.error : whenUnreadable;
  } catch {
    return whenUnreadable;
  }
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export async function getHealth(): Promise<HealthResponse> {
  const res = await fetch("/api/v1/health");
  if (!res.ok) throw new Error(await parseErrorMessage(res, `Health check failed: ${res.status}`));
  return res.json();
}

// Mirrors the role split in backend/src/entities/User.ts: admin is assigned, so
// it is a role a user can hold but never one they can register as.
export const REGISTRABLE_ROLES = ["student", "investor"] as const;
export const USER_ROLES = [...REGISTRABLE_ROLES, "admin"] as const;
export type RegistrableRole = (typeof REGISTRABLE_ROLES)[number];
export type UserRole = (typeof USER_ROLES)[number];
export type User = { id: string; email: string; role: UserRole; colorMode: ColorMode; active: boolean };
export type AdminUser = User & { createdAt: string };
export type ListEnvelope<T> = { items: T[]; page: number; pageSize: number; total: number; totalPages: number };

// The body the API gives a valid Clerk session that has no local `users` row yet (the reference's
// message for a deleted user). The page that finishes registration is where that visitor goes.
export const NO_LOCAL_ACCOUNT = "Token identifies a user that no longer exists";
export const ACCOUNT_EXISTS = "An account already exists for this sign-in";

// Attaches the Clerk session token as a bearer header (never a cookie, so the API has no CSRF
// surface) and handles a 401 as the reference did: a signed-in visitor with no local account
// goes to finish registering; anything else ends the session and goes to /login.
// shortcut: hard navigation, because this runs outside the React tree; swap for the router
// once an auth context makes the session reactive.
export async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getSessionToken();
  // new Headers(), not object spread: spreading a Headers instance yields {} and
  // would silently drop a caller's headers.
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(path, { ...init, headers });
  if (res.status === 401) await leaveAfterUnauthorized(res);
  return res;
}

// Not redirecting from the page it would redirect to: /register itself reads /auth/me to decide
// whether to show the form or the finish step, and a loop there would never settle.
async function leaveAfterUnauthorized(res: Response): Promise<void> {
  const here = window.location.pathname;
  if ((await parseErrorMessage(res.clone(), "")) === NO_LOCAL_ACCOUNT) {
    if (here !== "/register") window.location.assign("/register");
    return;
  }
  clearRoleHint();
  await endClerkSession();
  if (here !== "/login") window.location.assign("/login");
}

export async function getMe(): Promise<User> {
  const res = await authFetch("/api/v1/auth/me");
  if (!res.ok) throw new Error(await parseErrorMessage(res, "Could not load current user"));
  return res.json();
}

// Every list endpoint takes the same optional filter/sort/page params, so they
// serialise the same way: skip undefined, stringify the rest.
export function toQueryString(params: Record<string, unknown>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  const suffix = query.toString();
  return suffix ? `?${suffix}` : "";
}

export async function getJson<T>(path: string, errorMessage: string): Promise<T> {
  const res = await authFetch(path);
  if (!res.ok) throw new ApiError(await parseErrorMessage(res, errorMessage), res.status);
  return res.json();
}

// `null` for a 404 rather than an error, where the caller has an emptiness to draw and a
// failure would be the wrong treatment for it: a record that is gone is not a request that
// broke. Only 404 — every other status is still an error, so a 500 never reads as "nothing
// here".
export async function getJsonOrNull<T>(path: string, errorMessage: string): Promise<T | null> {
  const res = await authFetch(path);
  if (res.status === 404) return null;
  if (!res.ok) throw new ApiError(await parseErrorMessage(res, errorMessage), res.status);
  return res.json();
}

export async function sendJson<T>(
  method: "POST" | "PATCH" | "DELETE",
  path: string,
  body: unknown,
  errorMessage: string,
): Promise<T> {
  const res = await authFetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new ApiError(await parseErrorMessage(res, errorMessage), res.status);
  if (res.status === 204) return undefined as T;
  return res.json();
}

// Clerk signs people in; this completes the local half. The role is the only thing the body
// carries: the email comes from Clerk's verified primary address, so it cannot be claimed.
export function completeRegistration(role: RegistrableRole): Promise<{ user: User }> {
  return sendJson("POST", "/api/v1/auth/register", { role }, "Registration failed");
}

export function updateColorMode(colorMode: ColorMode): Promise<User> {
  return sendJson("PATCH", "/api/v1/auth/me", { colorMode }, "Could not save your appearance");
}

// Called after Clerk has verified the new address: the local row follows the sign-in service.
export function updateEmail(email: string): Promise<User> {
  return sendJson("PATCH", "/api/v1/auth/me", { email }, "Could not save your email");
}

export function updatePassword(currentPassword: string, newPassword: string): Promise<User> {
  return sendJson("PATCH", "/api/v1/auth/me", { currentPassword, newPassword }, "Could not change your password");
}

// Deletes the local account (owned rows cascade), then the Clerk user. The caller ends the session.
export function deleteAccount(currentPassword: string): Promise<void> {
  return sendJson("DELETE", "/api/v1/auth/me", { currentPassword }, "Could not delete your account");
}

export type AdminUserListParams = { page?: number; pageSize?: number; role?: UserRole; active?: boolean; q?: string };

export function getAdminUsers(params: AdminUserListParams = {}): Promise<ListEnvelope<AdminUser>> {
  return getJson(`/api/v1/admin/users${toQueryString(params)}`, "Could not load users");
}

export function getAdminUser(id: string): Promise<AdminUser | null> {
  return getJsonOrNull(`/api/v1/admin/users/${id}`, "Could not load this user");
}

export function updateAdminUser(id: string, input: Partial<Pick<AdminUser, "role" | "active">>): Promise<AdminUser> {
  return sendJson("PATCH", `/api/v1/admin/users/${id}`, input, "Could not update this user");
}

export function deleteAdminUser(id: string): Promise<void> {
  return sendJson("DELETE", `/api/v1/admin/users/${id}`, undefined, "Could not delete this account");
}

// --- Stories, Articles and Publishers (S01-09). Ported unchanged from frontend/src/api/client.ts. ---

// #40: mirrors backend/src/entities/Publisher.ts. CONTEXT.md "Terms Class" — the
// per-Publisher rights vocabulary deciding whether text may be served.
export const TERMS_CLASSES = ["open_metadata", "syndicated_excerpt", "internal_only", "licensed"] as const;
export type TermsClass = (typeof TERMS_CLASSES)[number];
// #85: mirrors backend/src/lib/publisherLeaning.ts. CONTEXT.md "Publisher
// Leaning" — a publisher's placement on a left/centre/right axis, taken from a
// published third-party rating and never Tessera's own inference. `source` is
// part of the value rather than a sibling of it, so no surface can render a
// rating without the credit its licence asks for; `null` where the rater has
// published nothing about this Publisher, which is the common case.
export const PUBLISHER_LEANINGS = ["left", "lean_left", "center", "lean_right", "right"] as const;
export type PublisherLeaning = (typeof PUBLISHER_LEANINGS)[number];
export type LeaningSource = {
  name: string;
  attribution: string;
  url: string;
  licence: string;
  licenceUrl: string;
};
export type LeaningRating = {
  rating: PublisherLeaning;
  // The rater's own wording. Rendered verbatim: a rating shown under a word they
  // do not use is a misquote of the only thing entitling us to show it at all.
  label: string;
  band: "left" | "centre" | "right";
  source: LeaningSource;
};

// #19: mirrors backend/src/entities/Story.ts's constrained vocabulary.
export const STORY_CATEGORIES = [
  "politics",
  "business",
  "technology",
  "science",
  "health",
  "world",
  "sports",
  "entertainment",
] as const;
export type StoryCategory = (typeof STORY_CATEGORIES)[number];

export function isStoryCategory(value: string): value is StoryCategory {
  return (STORY_CATEGORIES as readonly string[]).includes(value);
}

// CONTEXT.md "Analysis Text Mode" — mirrors backend/src/entities/Article.ts's
// ANALYSIS_TEXT_MODES, same as STORY_CATEGORIES mirrors the Story vocabulary.
export type AnalysisTextMode =
  | "metadata_only"
  | "feed_excerpt"
  | "api_content"
  | "licensed_full_text"
  | "manual_fixture";

// CONTEXT.md's Analysis Text Mode, said in words, beside the type it labels. The
// raw enum member is the backend's vocabulary, not a statement a reader can act
// on; the article index and the article record both filter and label on this
// ladder, so the words live with the vocabulary rather than in either page.
export const ANALYSIS_TEXT_MODES: Record<AnalysisTextMode, { label: string }> = {
  metadata_only: { label: "Metadata only" },
  feed_excerpt: { label: "Feed excerpt" },
  // Not "API content", whatever the rung is called in the ladder: since #47 this
  // text comes from Extraction reading the Publisher's own page, and no API ever
  // served it. The rung keeps its name in CONTEXT.md; the reader gets the truth.
  api_content: { label: "Extracted text" },
  licensed_full_text: { label: "Licensed full text" },
  manual_fixture: { label: "Manual fixture" },
};

export type StorySummary = {
  id: string;
  slug: string;
  title: string;
  summary: string | null;
  category: StoryCategory;
  firstSeenAt: string;
  lastSeenAt: string;
  // When the Story's membership last changed — distinct from lastSeenAt, which is
  // the newest member publish date. The two clocks mean different things.
  lastUpdatedAt: string;
  articleCount: number;
  coverageSpectrum: CoverageSpectrum;
};

export type CoverageSpectrum = {
  left: number;
  centre: number;
  right: number;
  unrated: number;
  total: number;
  blindspot: "left" | "centre" | "right" | null;
};

export type ArticleSummary = {
  id: string;
  title: string;
  url: string;
  publishedAt: string;
  analysisTextMode: AnalysisTextMode;
  publisher: { id: string; name: string; domain: string };
};

export type MarketPanel = {
  entity: { id: string; canonicalName: string; ticker: string };
  quote: {
    ticker: string;
    price: number;
    change: number;
    changePercent: number;
    previousClose: number;
    asOf: string;
    source: "tiingo" | "equibles" | "mock";
  };
  indicators: { sma50: number | null; rsi14: number | null; volatility: number | null };
  series: { date: string; close: number; adjClose: number }[];
};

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

// CONTEXT.md "Thread": Stories that continue one affair, in date order. `steps` are the at most five a page shows (lib/story_read.py).
export type ThreadStory = { id: string; title: string; shortHeadline: string | null; firstSeenAt: string; publisherCount: number };
export type StoryThread = { total: number; stories: ThreadStory[]; steps: ThreadStory[] };

// The slots S01-10 (analysis), S01-11 (timeline) and the role panels fill add their fields to this.
export type StoryDetail = StorySummary & {
  articles: ArticleSummary[];
  thread: StoryThread | null;
  // Admin only (S01-21): the Operator panel's provenance and merge history. Absent for every other role.
  adminPanel?: {
    clusteringRun: {
      id: string;
      status: string;
      startedAt: string;
      completedAt: string | null;
      embedded: number;
      considered: number;
      assigned: number;
      heldForReview: number;
      seeded: number;
      unclustered: number;
      storiesCreated: number;
      errorSummary: string | null;
    } | null;
    latestAnalysis: { id: string; lens: GenerationLens; promptVersion: string; status: string; completedAt: string } | null;
    mergeHistory: { id: string; mergedStoryId: string; mergedStory: { title: string }; createdAt: string; articles: unknown[] }[];
    mergeHistoryTotal: number;
  };
  studentPanel?: { collectionCount: number };
  market?: MarketPanel[] | null;
  marketStatus?: "ready" | "empty" | "unavailable";
  marketTotal?: number;
};

export type ArticleDetail = {
  id: string;
  title: string;
  url: string;
  // null where this Publisher's Terms Class does not clear its text for serving
  // (ADR-0032) — the body is still held for analysis, just not shown. Since the
  // default class became `licensed` this is the exception rather than the rule.
  analysisText: string | null;
  analysisTextMode: AnalysisTextMode;
  publishedAt: string;
  // The detail record carries the Publisher's rights class alongside its identity:
  // the rights copy names the rule that governed what this page serves (chapter
  // 04 item 9), and "which class" is a fact the response has to state.
  publisher: { id: string; name: string; domain: string; termsClass: TermsClass };
  // A third party's claim *about* this Publisher rather than a field of Tessera's
  // record of it, which is why it sits beside `publisher` and not inside it (#85).
  publisherLeaning: LeaningRating | null;
  story: { id: string; slug: string; title: string };
  // Other accepted Stories this Publisher also covers, most recently reported
  // first, capped at five (chapter 04 item 9's rail).
  relatedStories: { id: string; slug: string; title: string }[];
};

export type StorySortField = "lastUpdatedAt" | "firstSeenAt" | "title";

// The leaning filter runs over the three-way axis the coverage spectrum paints;
// the five AllSides ratings collapse onto it server-side.
export type LeaningBand = "left" | "centre" | "right";

export type StoryListParams = {
  page?: number;
  pageSize?: number;
  category?: StoryCategory;
  dateFrom?: string;
  dateTo?: string;
  sort?: `${StorySortField}:asc` | `${StorySortField}:desc`;
  leaning?: LeaningBand;
  publisher?: string;
  hasAnalysis?: boolean;
  // A title fragment, for the Story picker in BriefForm: typing narrows the
  // index rather than browsing it.
  q?: string;
  // Chapter 07 item 4: narrows to the Stories one clustering run seeded.
  clusteringRunId?: string;
};

// Mirrors backend/src/lib/listQuery.ts's shared filter+sort+pagination contract.
export function getStories(params: StoryListParams = {}): Promise<ListEnvelope<StorySummary>> {
  return getJson(`/api/v1/stories${toQueryString(params)}`, "Could not load Stories");
}

export function getStory(id: string): Promise<StoryDetail | null> {
  return getJsonOrNull(`/api/v1/stories/${id}`, "Could not load Story");
}

// #53: the flagship. Mirrors backend/src/entities/GenerationRun.ts and AnalysisClaim.ts. CONTEXT.md "Lens" — one
// role-specific claim type per generation, derived from the caller's role, so a Student and an Investor get
// different data from the same frozen evidence (ADR-0004).
export const GENERATION_LENSES = ["student_context", "investor_implication"] as const;
export type GenerationLens = (typeof GENERATION_LENSES)[number];

// A Lens named as itself: the Admin's select over the whole vocabulary. The analysis register's own labels are
// *claim group* headings ("Context"), not this, and collapsing the two would flatten a reader-facing distinction.
export const LENS_LABELS: Record<GenerationLens, string> = {
  student_context: "Student context",
  investor_implication: "Investor implication",
};

export const CORE_CLAIM_TYPES = ["consensus", "source_specific", "contradiction"] as const;
export type CoreClaimType = (typeof CORE_CLAIM_TYPES)[number];
export type ClaimType = CoreClaimType | GenerationLens;

// A row of the frozen EvidenceSet: the stable id a claim cites and the Article it resolves to. `excerpt` is null
// where the Publisher's Terms Class does not clear that text for serving (ADR-0032).
export type EvidenceRow = {
  evidenceId: string;
  articleId: string;
  title: string;
  url: string;
  publishedAt: string;
  publisher: { id: string; name: string; domain: string };
  sourceRank: number;
  selectionReason: "earliest_reporting" | "latest_reporting" | "centroid_rank";
  excerpt: string | null;
};

export type CitationRelationship = "supports" | "contradicts";
export type CitationSide = { relationship: CitationRelationship; citations: string[] };
export type AnalysisClaim = {
  id: string;
  claimType: ClaimType;
  text: string;
  citations: string[];
  citationSides: CitationSide[] | null;
};

// A failed run is a 200 carrying `status: "failed"` from the POST, not an HTTP error (ADR-0010). The read below
// serves completed runs only.
export type GenerationFailureCode =
  | "provider_error"
  | "unparseable_output"
  | "schema_violation"
  | "invalid_citations"
  | "below_claim_floor"
  | "content_changed";

export type Analysis = {
  id: string;
  storyId: string | null;
  lens: GenerationLens;
  promptVersion: string;
  status: "completed" | "failed";
  failureCode: GenerationFailureCode | null;
  articleCount: number;
  distinctPublisherCount: number;
  evidence: EvidenceRow[];
  claims: AnalysisClaim[];
  completedAt: string;
};

// What the Story endpoint answers: the analysis, plus whether this request paid for it. A Brief serves the same
// analysis without that flag.
export type StoryAnalysis = Analysis & { reused: boolean };

// Synchronous: one request selects and freezes the evidence, calls the model, validates the citations and answers with the
// finished run. `lens` is only for an Admin, who belongs to neither reading audience and so has to name one; the backend
// refuses a Lens from a Student or an Investor, whose own role decides it (ADR-0027).
export function requestStoryAnalysis(storyId: string, lens?: GenerationLens): Promise<StoryAnalysis> {
  return sendJson("POST", `/api/v1/stories/${storyId}/analysis`, lens ? { lens } : {}, "Could not analyse this Story");
}

// `lens` is sent only by an Admin: a reader's Lens is their role's, and naming one is refused (ADR-0027).
export async function getStoryAnalysis(storyId: string, lens?: GenerationLens): Promise<StoryAnalysis | null> {
  const data = await getJson<Analysis | null>(
    `/api/v1/stories/${storyId}/analysis${toQueryString({ lens })}`,
    "Could not load this Story's existing analysis",
  );
  return data && "status" in data ? { ...data, reused: false } : null;
}


// Chapter 04 item 6: the article index. Every row is an accepted Story member —
// the firehose stays invisible server-side, so the type carries the Story a row
// is a member of rather than making it optional.
export type ArticleIndexItem = ArticleSummary & {
  publisherLeaning: LeaningRating | null;
  story: { id: string; slug: string; title: string };
};

export type ArticleListParams = {
  page?: number;
  pageSize?: number;
  dateFrom?: string;
  dateTo?: string;
  sort?: "publishedAt:asc" | "publishedAt:desc";
  leaning?: LeaningBand;
  publisher?: string;
  textMode?: AnalysisTextMode;
};

export function getArticles(params: ArticleListParams = {}): Promise<ListEnvelope<ArticleIndexItem>> {
  return getJson(`/api/v1/articles${toQueryString(params)}`, "Could not load Articles");
}

// The typeahead behind the Publisher filter on /stories and /articles: at most
// ten names with accepted coverage, so a corpus of ~4,540 publisher rows is
// narrowed by typing rather than scrolled through.
export type PublisherSuggestion = {
  id: string;
  name: string;
  domain: string;
  acceptedArticleCount: number;
  leaning: LeaningRating | null;
};

export function getPublishers(q: string): Promise<{ items: PublisherSuggestion[] }> {
  return getJson(`/api/v1/publishers${toQueryString({ q })}`, "Could not load publishers");
}

export function getArticle(id: string): Promise<ArticleDetail | null> {
  return getJsonOrNull(`/api/v1/articles/${id}`, "Could not load Article");
}

// #22: mirrors backend/src/routes/search.ts's hybrid (FTS + vector, RRF) search.

// CONTEXT.md "Timeline" — mirrors backend/src/timeline/buildTimeline.ts. A *computed*
// read view: nothing here is generated, so it is a plain fetch on render, unlike the
// analysis on the same record.
export type TimelineGranularity = "hour" | "day" | "week";

// `storyId` is on every point because the seam is shared: a Story's timeline knows
// whose points these are, and the search timeline (#65) groups by it into lanes.
export type TimelinePoint = ArticleSummary & { storyId: string | null };

export type TimelineEvent =
  | { kind: "evidence_frozen"; id: string; at: string; articleCount: number }
  | { kind: "analysis_completed"; id: string; at: string; lens: GenerationLens };

export type Timeline = {
  from: string | null;
  to: string | null;
  granularity: TimelineGranularity;
  points: TimelinePoint[];
  events: TimelineEvent[];
  volume: { periodStart: string; count: number }[];
};

export function getStoryTimeline(id: string): Promise<Timeline> {
  return getJson(`/api/v1/stories/${id}/timeline`, "Could not load this Story's timeline");
}

// #22: mirrors backend/src/routes/search.ts's hybrid (FTS + vector, RRF) search.
export type SearchSortField = "relevance" | "publishedAt";

// No analysisText: body text is served only by the Article detail endpoint, so a
// result links through to it rather than carrying it. That is one read path per
// body, which is what keeps the Terms Class check in one place (ADR-0032).
export type SearchResult = ArticleSummary & {
  story: { id: string; slug: string; title: string };
  score: number;
};

export type SearchParams = {
  q: string;
  page?: number;
  pageSize?: number;
  category?: StoryCategory;
  dateFrom?: string;
  dateTo?: string;
  sort?: `${SearchSortField}:asc` | `${SearchSortField}:desc`;
  // Chapter 06 item 4: narrows to Stories whose accepted members resolve to this
  // Ticker, and stands in for `q` — a watchlist row links here with no term typed.
  ticker?: string;
};

export function search(params: SearchParams): Promise<ListEnvelope<SearchResult>> {
  return getJson(`/api/v1/search${toQueryString(params)}`, "Could not run this search");
}

// #65: the same query's matches on one time axis, grouped into a lane per Story. Mirrors
// backend/src/routes/search.ts — the axis is the timeline seam's, and relevance is the
// search endpoint's, so both surfaces agree about what matched.
export type SearchTimelineLane = {
  // The same Story projection a result row carries, so both readings of a search name a
  // Story the one way.
  story: { id: string; slug: string; title: string };
  // Index-aligned with `volume` on the timeline itself: a lane is bucketed against the
  // shared axis, never its own span, which is what makes parallel coverage read as
  // parallel rather than as two charts.
  volume: number[];
};

export type SearchTimelineResult = Timeline & {
  lanes: SearchTimelineLane[];
  // Every match the query has, which can be more than one axis carries — the endpoint
  // takes the most relevant up to its cap, and this is how the reader is told so.
  total: number;
};

// No page, no pageSize, no sort: a timeline is a set, and its order is time. The endpoint
// accepts all three so a URL switched over from /search never dead-ends, and pins the axis
// to relevance itself, so leaving them off here cannot read differently from carrying them.
// `ticker` rides along for the same reason (chapter 06 item 4).
export type SearchTimelineParams = Pick<SearchParams, "q" | "category" | "dateFrom" | "dateTo" | "ticker">;

export function searchTimeline(params: SearchTimelineParams): Promise<SearchTimelineResult> {
  return getJson(
    `/api/v1/search/timeline${toQueryString(params)}`,
    "Could not build this timeline",
  );
}

// #68, #69 (S01-12): the reader's graph, mirroring backend/src/graph/loadGraphView.ts. The endpoint takes no
// parameters on the global view: every bound is the server's, so there is nothing to pass and nothing a caller
// could widen. The merge-review queue's types (the Admin half) arrive with S01-22.
//
// The three kinds that promote (ADR-0028 — a Theme is never an Entity), mirroring PROMOTABLE_KINDS in
// backend/src/graph/config.ts. A labelled vocabulary rather than a bare string, because it is displayed.
export const ENTITY_KINDS = ["person", "organization", "location"] as const;
export type EntityKind = (typeof ENTITY_KINDS)[number];

// CONTEXT.md's own words for the three promotable kinds. Not "place" for `location`: the glossary fixes these terms
// for code, docs and conversation alike, and a label that renames one of them on screen makes the reader's word and
// the codebase's word differ.
export const ENTITY_KIND_LABELS: Record<EntityKind, string> = {
  person: "person",
  organization: "organization",
  location: "location",
};

export type GraphNode = { id: string; kind: EntityKind; canonicalName: string; articleCount: number };

// The pair as stored — ordered by id, one row per pair — with the number of Articles that reported both names
// together as its weight.
export type GraphEdge = { entityAId: string; entityBId: string; weight: number };

export type GraphView = {
  // The two rules the page has to state in the reader's own language: the rolling window this corpus is kept for,
  // and how much reporting a name needs before it is in the graph at all. Read from the backend rather than
  // restated here, so the page cannot drift from the pass that built what it is drawing.
  retainedDays: number;
  promotionFloor: number;
  // The whole working set, against `nodes.length` — what lets the page say it is showing part of the graph
  // instead of implying it is showing all of it.
  entityCount: number;
  articleCount: number;
  from: string | null;
  to: string | null;
  nodes: GraphNode[];
  edges: GraphEdge[];
};

export function getGraphView(): Promise<GraphView> {
  return getJson("/api/v1/graph", "Could not load the knowledge graph");
}

// One Entity's neighbourhood, reached by clicking a name in the global view. The same node and edge bounds as
// above, applied by the same read path server-side, so the two pictures cannot disagree about what is in the graph.
export type EntityProfile = {
  id: string;
  kind: EntityKind;
  canonicalName: string;
  articleCount: number;
  from: string | null;
  to: string | null;
  // The other surface names a merge folded into this one, normalized — what an alias is remembered as
  // (backend/src/entities/EntityAlias.ts), so the page says so rather than implying these were reported this way.
  aliases: string[];
};

// A Theme this name is reported under, with how much of its reporting carries it. Never a node (ADR-0028) — the
// head of the list, so the page states the count beside each.
export type ThemeFacet = { theme: string; articleCount: number };

export type Neighbourhood = {
  retainedDays: number;
  promotionFloor: number;
  // How far out the picture reaches, stated because a reader cannot see a hop count in a layout. Fixed
  // server-side: one hop is what "neighbourhood" means.
  depth: number;
  focus: EntityProfile;
  // The facet in force, echoed back, and the vocabulary to choose from — computed over the focus's whole
  // reporting rather than the filtered slice, so switching facets is never a dead end.
  theme: string | null;
  themes: ThemeFacet[];
  // Neighbours the focus has, against `nodes.length - 1` drawn: the same "part of, not all of" the global view
  // states with `entityCount`.
  neighbourCount: number;
  nodes: GraphNode[];
  edges: GraphEdge[];
};

// The reporting one edge was observed in — the citation invariant made openable. Metadata only, whatever a
// Publisher's Terms Class allows: a body is served from the Article record alone, which is the one place that
// class is consulted (ADR-0032). `story` is null while an Article's Story membership is not accepted, so the link
// is offered only where it resolves.
export type EdgeCitation = ArticleSummary & { story: { id: string; slug: string; title: string } | null };

// `weight` is the edge's whole weight, which may exceed the citations returned — the page states both rather than
// implying the list is all of it.
export type EdgeCitations = { weight: number; citations: EdgeCitation[] };

export function getEntityNeighbourhood(entityId: string, theme?: string | null): Promise<Neighbourhood> {
  return getJson(
    `/api/v1/graph/entities/${entityId}${toQueryString({ theme: theme ?? undefined })}`,
    "Could not load this Entity",
  );
}

// `null` where the graph holds no edge for the pair. The endpoint 404s that rather than answering an empty list,
// because an empty list would assert a co-mention that was never reported — but a drawer is only ever opened on a
// line the page just drew, so the reader's case is an edge the hourly pass rolled away between the two requests.
// That is an absence, not a failed request, and the page states it as one.
export function getEdgeCitations(
  entityId: string,
  otherEntityId: string,
  theme?: string | null,
): Promise<EdgeCitations | null> {
  return getJsonOrNull(
    `/api/v1/graph/entities/${entityId}/edges/${otherEntityId}${toQueryString({ theme: theme ?? undefined })}`,
    "Could not load the reporting behind this link",
  );
}

// --- Dashboards (S01-13). Ported unchanged from frontend/src/api/client.ts; the Investor dashboard and watchlist are S01-16's. ---

// The study session's counts: a Student with no cards has a deck to make, and a Student with nothing due is finished for
// today. `nextDueAt` is what lets the second of those say when. The study session (S01-18) reads the same counts.
export type StudySummary = {
  dueCount: number;
  totalCount: number;
  nextDueAt: string | null;
};

// ADR-0004: distinct shapes per role, not one endpoint with a lens flag — mirrors backend/src/routes/dashboard.ts.
// Named *DashboardData, not *Dashboard: the components of that name live beside the route, and a file importing both a
// type and its component would collide.
export type StudentDashboardData = {
  role: "student";
  studyCollections: { id: string; title: string; category: StoryCategory }[];
  flashcards: StudySummary;
};

export type Sector = { category: StoryCategory; storyCount: number; articleCount: number };
// #56: a Story an Investor can read comparatively — two or more Publishers' accepted, citable reporting. No article
// count: the members counted for eligibility are a subset of the accepted members `/stories` counts.
export type ComparableStory = {
  id: string;
  title: string;
  category: StoryCategory;
  publisherCount: number;
  lastSeenAt: string;
  coverageSpectrum: CoverageSpectrum;
};
export type InvestorDashboardData = {
  role: "investor";
  watchlist: WatchlistDashboardItem[];
  watchlistTotal: number;
  sectors: Sector[];
  comparableStories: ComparableStory[];
};

export type WatchlistItem = { id: string; kind: "sector" | "ticker"; value: string; createdAt: string };
// What a Ticker row's `stats` carries (chapter 06 item 3).
export type TickerStoryStats = { storyCount: number; lastUpdatedAt: string | null };
export type WatchlistCoverage = {
  storyCount: number;
  articleCount: number;
  analysedCount: number;
  coverageSpectrum: CoverageSpectrum;
};
export type WatchlistDashboardItem = WatchlistItem & {
  quote?: MarketPanel["quote"] | null;
  quoteStatus?: "ready" | "empty" | "unavailable";
  coverage?: WatchlistCoverage;
  stats?: TickerStoryStats;
};

export type ConnectorKind = "gdelt_gkg" | "gdelt_doc" | "rss" | "readability";
export type ConnectorSummary = {
  id: string;
  name: string;
  kind: ConnectorKind;
  endpoint: string;
  feedProvidesFullText: boolean | null;
  enabled: boolean;
};

export type PublisherSummary = {
  id: string;
  name: string;
  domain: string;
  termsClass: TermsClass;
  leaning: LeaningRating | null;
  articleCount: number;
};

// #39: mirrors backend/src/entities/IngestionRun.ts. CONTEXT.md "IngestionRun" — one invocation of one connector, read
// from Postgres rather than the queue, so the register renders with the worker down (ADR-0024).
export type IngestionRunStatus = "running" | "succeeded" | "failed";
export type IngestionRunSummary = {
  id: string;
  connectorId: string;
  connectorName: string;
  status: IngestionRunStatus;
  startedAt: string;
  completedAt: string | null;
  discovered: number;
  inserted: number;
  enriched: number;
  duplicate: number;
  rejectedByPolicy: number;
  failed: number;
  errorSummary: string | null;
  // False where this run's counts have no rows to land on — every run before the linkage migration, or one whose
  // articles are all still unclustered. The console states that rather than linking.
  articlesLinked?: boolean;
};

// #49: mirrors backend/src/entities/ClusteringRun.ts (ADR-0026).
export type ClusteringRunSummary = {
  id: string;
  status: IngestionRunStatus;
  startedAt: string;
  completedAt: string | null;
  embedded: number;
  considered: number;
  assigned: number;
  // #50: ADR-0026's review band, its own counter because a proposal is neither assigned nor unclustered.
  heldForReview: number;
  seeded: number;
  unclustered: number;
  storiesCreated: number;
  errorSummary: string | null;
};

// #66: mirrors backend/src/entities/EntityResolutionRun.ts.
export type EntityResolutionRunSummary = {
  id: string;
  status: IngestionRunStatus;
  startedAt: string;
  completedAt: string | null;
  annotationsRead: number;
  articlesRead: number;
  considered: number;
  promoted: number;
  belowFloor: number;
  demoted: number;
  edgesBuilt: number;
  // #67: pairs the pass merged itself above the automatic bar and pairs it held for review beneath it.
  merged: number;
  proposed: number;
  errorSummary: string | null;
};

// #57: mirrors backend/src/entities/PromptTemplate.ts. Four knobs, and deliberately no fifth: the citation validation
// layer lives below the prompt in backend code and is not addressable from this surface (ADR-0021).
export type PromptParams = {
  tone: string;
  claimCount: { min: number; max: number };
  lensEmphasis: string;
  surfacedClaimTypes: CoreClaimType[];
};

export type PromptTemplateSummary = {
  id: string;
  version: string;
  params: PromptParams;
  isCurrent: boolean;
  createdAt: string;
  // How many GenerationRuns reference this version — the number that says what tuning reaches.
  generationRunCount?: number;
};

// #57: create, then activate. Creating one changes nothing about what is generated; the current prompt version is part of
// the reuse key. Activation is the only mutation: a version is superseded by making another current, never switched off.
export function createPromptTemplate(input: { version: string; params: PromptParams }): Promise<PromptTemplateSummary> {
  return sendJson("POST", "/api/v1/prompt-templates", input, "Could not create this prompt version");
}

export function setPromptTemplateCurrent(id: string): Promise<PromptTemplateSummary> {
  return sendJson("PATCH", `/api/v1/prompt-templates/${id}`, { isCurrent: true }, "Could not make this prompt version current");
}

export type PublisherPage = {
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
  // The corpus-wide article-count max the measure bars are sized against, so a bar's length means the same thing on
  // every page (chapter 07 item 5).
  corpusWidestArticleCount: number;
  q: string;
  items: PublisherSummary[];
};

// Chapter 07 item 8: what is actually in the corpus, as counts. Mirrors backend/src/lib/corpusCounts.ts.
export type CorpusCounts = {
  analysisModes: { mode: AnalysisTextMode; articleCount: number; clusteredCount: number }[];
  stories: { total: number; curated: number; insideRecencyWindow: number };
  assignments: { autoAccepted: number; pendingReview: number; unassigned: number };
  publishers: number;
  entities: number;
  entityEdges: number;
  mergeProposalsOutstanding: number;
  users: { role: UserRole; active: number; inactive: number }[];
  recencyWindowHours: number;
};

export type AdminDashboardData = {
  role: "admin";
  userCounts: Record<UserRole, number>;
  corpusCounts: CorpusCounts;
  connectors: ConnectorSummary[];
  ingestionRuns: IngestionRunSummary[];
  clusteringRuns: ClusteringRunSummary[];
  entityResolutionRuns: EntityResolutionRunSummary[];
  promptClaimCountRange: { min: number; max: number };
  promptTemplates: PromptTemplateSummary[];
};

export function getStudentDashboard(): Promise<StudentDashboardData> {
  return getJson("/api/v1/dashboard/student", "Could not load this dashboard");
}

export function getInvestorDashboard(): Promise<InvestorDashboardData> {
  return getJson("/api/v1/dashboard/investor", "Could not load this dashboard");
}

export function addToWatchlist(input: { kind: "sector" | "ticker"; value: string }): Promise<WatchlistItem> {
  return sendJson("POST", "/api/v1/watchlist", input, "Could not add this to your watchlist");
}

export function removeFromWatchlist(id: string): Promise<void> {
  return sendJson("DELETE", `/api/v1/watchlist/${id}`, undefined, "Could not remove this from your watchlist");
}

export function requestStoryMarketRead(storyId: string): Promise<{ marketRead: MarketRead }> {
  return sendJson("POST", `/api/v1/stories/${storyId}/market-read`, {}, "Could not generate this market read");
}

export function getAdminDashboard(): Promise<AdminDashboardData> {
  return getJson("/api/v1/dashboard/admin", "Could not load this dashboard");
}

export function getAdminPublishers(params: { q?: string; page?: number } = {}): Promise<PublisherPage> {
  return getJson(`/api/v1/admin/publishers${toQueryString(params)}`, "Could not load Publishers");
}

// Ported from frontend/src/api/client.ts (S01-19). Mirrors server/src/tessera/routes/ingestion.py. All Admin-only on the API; the
// console is only ever rendered for an Admin. The run command is an enqueue, so what comes back is an acknowledgement and not a
// run: the IngestionRun appears in the dashboard payload once the worker has executed it (ADR-0024).
export type IngestionRunAccepted = { connectorId: string; status: "accepted" };

export function runIngestionConnector(connectorId: string): Promise<IngestionRunAccepted> {
  return sendJson("POST", `/api/v1/ingestion/connectors/${connectorId}/run`, undefined, "Could not run this connector");
}

export function setConnectorEnabled(connectorId: string, enabled: boolean): Promise<ConnectorSummary> {
  return sendJson("PATCH", `/api/v1/ingestion/connectors/${connectorId}`, { enabled }, "Could not update this connector");
}

export type ConnectorInput = {
  name: string;
  kind: ConnectorKind;
  endpoint: string;
  feedProvidesFullText?: boolean | null;
  enabled?: boolean;
};

export function createIngestionConnector(input: ConnectorInput): Promise<ConnectorSummary> {
  return sendJson("POST", "/api/v1/ingestion/connectors", input, "Could not create this connector");
}

export function updateIngestionConnector(connectorId: string, input: Partial<ConnectorInput>): Promise<ConnectorSummary> {
  return sendJson("PATCH", `/api/v1/ingestion/connectors/${connectorId}`, input, "Could not update this connector");
}

// No `id`: the reference's body never carried one (TypeORM's `remove` clears it), and the parity case compares the body.
export type ConnectorDeleteResult = { status: "deleted"; runsRetained: number; message: string };

export function deleteIngestionConnector(connectorId: string): Promise<ConnectorDeleteResult> {
  return sendJson("DELETE", `/api/v1/ingestion/connectors/${connectorId}`, undefined, "Could not delete this connector");
}

// The run drill-down: one run's articles, inserted or enriched, with no Story-membership filter, because a clickable count lands
// on exactly the rows it counted. `story` is a membership label (whether a row can open its Article record), not a filter.
export type RunArticle = {
  id: string;
  title: string;
  url: string;
  publishedAt: string;
  analysisTextMode: AnalysisTextMode;
  publisher: { id: string; name: string };
  story: { id: string; slug: string; title: string } | null;
};

export type IngestionRunArticles = {
  run: IngestionRunSummary;
  kind: "inserted" | "enriched";
  items: RunArticle[];
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
};

export function getIngestionRunArticles(runId: string, kind: "inserted" | "enriched", page: number): Promise<IngestionRunArticles> {
  return getJson(`/api/v1/ingestion/runs/${runId}/articles${toQueryString({ kind, page })}`, "Could not load this run's articles");
}

// Ported from frontend/src/api/client.ts (S01-17). Mirrors server/src/tessera/routes/briefs.py.
export const DEFAULT_ARTICLE_CAPACITY_LIMIT = 20;

export type BriefSummary = {
  id: string;
  title: string;
  note: string | null;
  category: StoryCategory;
  articleCapacityLimit: number;
  coverImageKey: string | null;
  coverImageUrl: string | null;
  // Chapter 04 item 5: the Story this Brief is built on. A summary on the index;
  // the record serves the full public Story shape /stories/:id does.
  story: { id: string; slug: string; title: string };
  // #55: the GenerationRun this Brief froze, or null for one kept without one. The
  // claims themselves come with the record, not with a summary.
  generationRunId: string | null;
  ownerId: string;
  // The frozen generation's evidence rows (0 without one) — what the mandated
  // articleCapacityLimit now caps.
  articleCount: number;
  createdAt: string;
  updatedAt: string;
};

// The saved analysis arrives whole with the Brief: the same frozen claims, evidence
// and citations Story detail renders, read back from the run the Brief pins (#55).
export type BriefDetail = BriefSummary & { story: StorySummary; analysis: Analysis | null };

export type BriefSortField = "createdAt" | "updatedAt" | "title";

export type BriefListParams = {
  page?: number;
  pageSize?: number;
  category?: StoryCategory;
  dateFrom?: string;
  dateTo?: string;
  sort?: `${BriefSortField}:asc` | `${BriefSortField}:desc`;
};

export type BriefInput = {
  title: string;
  note?: string | null;
  category: StoryCategory;
  // The Story the Brief is built on. Required on create (or derived from
  // generationRunId when saving an analysis); refused on update — the backend
  // words the refusal "A Brief's Story is fixed when it is made".
  storyId?: string;
  articleCapacityLimit?: number;
  generationRunId?: string | null;
};

export function getBriefs(params: BriefListParams = {}): Promise<ListEnvelope<BriefSummary>> {
  return getJson(`/api/v1/briefs${toQueryString(params)}`, "Could not load Briefs");
}

export function getBrief(id: string): Promise<BriefDetail | null> {
  return getJsonOrNull(`/api/v1/briefs/${id}`, "Could not load this Brief");
}

export function createBrief(input: BriefInput): Promise<BriefSummary> {
  return sendJson("POST", "/api/v1/briefs", input, "Could not create this Brief");
}

// #55: the same endpoint, one field. What comes back is a Brief the caller owns, its
// title and category pre-filled from the Story and the analysis' own evidence pinned
// — so saving an analysis is creating a Brief, which is why an Admin cannot do it.
export function saveAnalysisToBrief(generationRunId: string): Promise<BriefSummary> {
  return sendJson("POST", "/api/v1/briefs", { generationRunId }, "Could not save this analysis");
}

export function updateBrief(id: string, input: Partial<BriefInput>): Promise<BriefSummary> {
  return sendJson("PATCH", `/api/v1/briefs/${id}`, input, "Could not update this Brief");
}

export function deleteBrief(id: string): Promise<void> {
  return sendJson("DELETE", `/api/v1/briefs/${id}`, undefined, "Could not delete this Brief");
}

// The set the upload endpoint accepts, spelled once for the two file inputs that
// hint it (the Brief form and the Brief record page). The gate is the server's
// byte-signature sniff (backend/src/lib/imageValidation.ts) — this is the file
// picker's filter, not the rule.
export const COVER_IMAGE_ACCEPT = "image/jpeg,image/png,image/webp";

// #21: multipart, so this bypasses sendJson's JSON body/Content-Type entirely
// (the browser sets the multipart boundary on its own when given a FormData).
export async function uploadBriefCoverImage(briefId: string, file: File): Promise<BriefSummary> {
  const body = new FormData();
  body.set("coverImage", file);
  const res = await authFetch(`/api/v1/briefs/${briefId}/cover-image`, { method: "POST", body });
  if (!res.ok) throw new Error(await parseErrorMessage(res, "Could not upload this cover image"));
  return res.json();
}

// The cover image is owner-only, so it comes back from a guarded endpoint that
// needs the bearer token — which an <img src> can't send. Callers fetch the
// bytes here and point the <img> at an object URL instead (see BriefDetail).
export async function fetchBriefCoverImage(coverImageUrl: string): Promise<Blob> {
  const res = await authFetch(coverImageUrl);
  if (!res.ok) throw new Error(await parseErrorMessage(res, "Could not load this cover image"));
  return res.blob();
}

// #58: the Student's flashcards (ADR-0021). A card is a question in front of an
// AnalysisClaim, so its answer and citations are the claim's own — the same cited
// claims the analysis register renders, read back through the frozen EvidenceSet
// (backend/src/flashcards/deck.ts). Nothing here can carry an uncited answer.
export type FlashcardCitation = {
  evidenceId: string;
  articleId: string;
  title: string;
  publisherName: string;
  publishedAt: string;
};

export type Flashcard = {
  id: string;
  question: string;
  answer: string;
  claimType: ClaimType;
  citations: FlashcardCitation[];
  storyId: string | null;
  storyTitle: string;
  generationRunId: string | null;
  // SM-2's state, as the backend advances it. Shown rather than hidden: a reader
  // deciding how hard a card was is entitled to know it comes back in six days.
  repetitions: number;
  easeFactor: number;
  intervalDays: number;
  dueAt: string;
  lastReviewedAt: string | null;
};

// The study session: what is due now, with `StudySummary`'s counts (Dashboards section above).
export type StudyDeck = StudySummary & {
  items: Flashcard[];
  cards?: Flashcard[];
};

export type FlashcardDeck = {
  generationRunId: string;
  storyId: string;
  storyTitle: string;
  cards: Flashcard[];
};

// SM-2 grades 0–5; these are the four a person can tell apart. The numbers are the
// algorithm's (backend/src/flashcards/sm2.ts) — 3 is the pass mark, so "Again" is the
// only one that lapses the card.
export type ReviewGrade = 0 | 1 | 2 | 3 | 4 | 5;

export const REVIEW_GRADES = [
  { grade: 0, label: "Again" },
  { grade: 3, label: "Hard" },
  { grade: 4, label: "Good" },
  { grade: 5, label: "Easy" },
] as const satisfies readonly { grade: ReviewGrade; label: string }[];

// Making a deck may cost money and creates rows a Student owns. Asking twice is safe: existing cards keep their schedule.
export function makeFlashcards(generationRunId: string): Promise<FlashcardDeck> {
  return sendJson("POST", "/api/v1/flashcards", { generationRunId }, "Could not make flashcards");
}

export function getStudyDeck(): Promise<StudyDeck> {
  return getJson("/api/v1/flashcards", "Could not load your flashcards");
}

export function reviewFlashcard(id: string, grade: ReviewGrade): Promise<Flashcard> {
  return sendJson("POST", `/api/v1/flashcards/${id}/reviews`, { grade }, "Could not record this review");
}

export type AllFlashcards = {
  cards: Flashcard[];
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
};

export function getAllFlashcards(options: { page?: number; pageSize?: number; status?: "all" | "due" | "upcoming"; q?: string } = {}): Promise<AllFlashcards> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(options)) if (value !== undefined && value !== "") params.set(key, String(value));
  return getJson(`/api/v1/flashcards/all${params.size ? `?${params}` : ""}`, "Could not load your flashcards");
}

export function generateFlashcardsFromSearch(input: { q: string; count: 5 | 10 | 20; answerLength: "one_word" | "one_line" | "full" }): Promise<{ cards: Flashcard[] }> {
  return sendJson("POST", "/api/v1/flashcards/search", input, "Could not generate flashcards");
}

export function updateFlashcard(id: string, input: { question?: string; answer?: string }): Promise<Flashcard> {
  return sendJson("PATCH", `/api/v1/flashcards/${id}`, input, "Could not update flashcard");
}

export async function deleteFlashcard(id: string): Promise<void> {
  const res = await authFetch(`/api/v1/flashcards/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await parseErrorMessage(res, "Could not delete flashcard"));
}

export function getFlashcardHistory(id: string): Promise<{ items: { grade: number; reviewedAt: string }[] }> {
  return getJson(`/api/v1/flashcards/${id}/history`, "Could not load study history");
}

// Ported from frontend/src/api/client.ts (S01-21). Mirrors server/src/tessera/routes/clustering.py. All Admin-only on the API.
// The trigger is an enqueue, so what comes back is an acknowledgement and not a run: the ClusteringRun appears in the dashboard
// payload once the worker has executed it (ADR-0026). No id in the path: clustering is one pass over the whole corpus.
export type ClusteringRunAccepted = { status: "accepted" };

export function runClustering(): Promise<ClusteringRunAccepted> {
  return sendJson("POST", "/api/v1/clustering/runs", undefined, "Could not run clustering");
}

// #66: the Admin resolution trigger, an enqueue for the same reason the two above it
// are. `ClusteringRunAccepted` reused rather than a third identical alias: every
// accepted enqueue on this surface answers the same one thing.
export function runEntityResolution(): Promise<ClusteringRunAccepted> {
  return sendJson("POST", "/api/v1/graph/resolution-runs", undefined, "Could not run entity resolution");
}

// #50: the review queue. CONTEXT.md "Story Assignment": a proposal in the band beneath the auto-accept threshold, invisible to every
// reader until an Admin decides it. A row is the Article, the Story proposed for it, and the score behind the proposal.
export type PendingAssignment = ArticleSummary & {
  // Nullable because the column is: nothing in the schema ties a score to the decision beside it, so the console states an absent
  // one rather than crashing on it.
  score: number | null;
  proposedStory: { id: string; slug: string; title: string; category: StoryCategory };
};

export type AssignmentDecision = "accept" | "reject";
export type DecidedAssignment = { articleId: string; storyId: string; decision: AssignmentDecision };

export function getPendingAssignments(params: { page?: number } = {}): Promise<ListEnvelope<PendingAssignment>> {
  return getJson(`/api/v1/clustering/pending${toQueryString(params)}`, "Could not load the review queue");
}

export function decidePendingAssignment(articleId: string, decision: AssignmentDecision): Promise<DecidedAssignment> {
  return sendJson("PATCH", `/api/v1/clustering/pending/${articleId}`, { decision }, "Could not record this decision");
}

// #67: the merge review queue (ported from frontend/src/api/client.ts): both surface names, the kind they share, and the reporting
// behind each side. One `kind` on the proposal: candidate pairs are same-kind by construction.
export type MergeProposalSide = {
  id: string;
  kind: EntityKind;
  // The surface form GDELT reported, not the fold the similarity was measured over.
  canonicalName: string;
  articleCount: number;
  // A sample, not the side's whole reporting: enough to recognise which name this is.
  // `story` is the membership label the graph seam attaches, never a filter: reporting a
  // reader can open as a record, against reporting they can only open at its Publisher.
  articles: {
    id: string;
    title: string;
    url: string;
    publishedAt: string;
    story: { id: string; slug: string; title: string } | null;
  }[];
};

export type MergeProposal = {
  id: string;
  similarity: number;
  kind: EntityKind;
  survivor: MergeProposalSide;
  merged: MergeProposalSide;
};

export type MergeProposalDecision = "accept" | "refuse";
export type DecidedMergeProposal = {
  proposalId: string;
  decision: MergeProposalDecision;
  survivorEntityId: string;
  mergedEntityId: string;
};

// The corpus rides with the queue, as it rides with both reader surfaces: this list reads
// the firehose through the graph's seam, and AGENTS.md exempts that seam on the condition
// that a surface drawing it says so.
export function getMergeProposals(
  params: { page?: number } = {},
): Promise<ListEnvelope<MergeProposal> & { retainedDays: number }> {
  return getJson(`/api/v1/graph/merge-proposals${toQueryString(params)}`, "Could not load the merge review queue");
}

export function decideMergeProposal(
  proposalId: string,
  decision: MergeProposalDecision,
): Promise<DecidedMergeProposal> {
  return sendJson(
    "PATCH",
    `/api/v1/graph/merge-proposals/${proposalId}`,
    { decision },
    "Could not record this decision",
  );
}

// #52: the merge. Unlike the run trigger this is not an enqueue: the Stories are corrected in the request.
export type StoryMerge = { survivorStoryId: string; mergedStoryId: string; movedArticles: number };

export function mergeStories(survivorStoryId: string, mergedStoryId: string): Promise<StoryMerge> {
  return sendJson("POST", "/api/v1/clustering/merges", { survivorStoryId, mergedStoryId }, "Could not merge these Stories");
}

export type StoryUnmerge = { status: "unmerged"; survivorStoryId: string; restoredStoryId: string; restoredArticles: number };

export function unmergeStory(mergeId: string): Promise<StoryUnmerge> {
  return sendJson("POST", `/api/v1/clustering/merges/${mergeId}/unmerge`, {}, "Could not unmerge this Story");
}

// Admin only, and for good: no later clustering pass puts the Story back (ADR-0047).
export function removeFromThread(storyId: string): Promise<void> {
  return sendJson("DELETE", `/api/v1/stories/${storyId}/thread`, undefined, "Could not remove this Story from its Thread");
}
