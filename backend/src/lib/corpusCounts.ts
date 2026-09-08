import { AppDataSource } from "../data-source";
import { ANALYSIS_TEXT_MODES, type AnalysisTextMode } from "../entities/Article";
import { USER_ROLES, type UserRole } from "../entities/User";
import { RECENCY_WINDOW_HOURS } from "../clustering/config";
import { acceptedMembership } from "./storyMembership";
import { cacheGet, cacheSet, ttlFromEnv } from "./cache";

// Chapter 07 item 8: what is actually in the corpus, as counts. These were only
// discoverable by opening psql, and they explain most of what looks wrong about
// the product — 40k articles that can never cluster, Stories outside the recency
// window, 724 outstanding merge proposals nothing on the console stated.
//
// COUNT(*) with grouping over 40,000-row tables, so the panel is cached in Redis
// with a short TTL rather than recomputed per page load; without Redis (the dev
// default and the whole test stack) it is computed inline, which is exactly the
// cost the cache exists to avoid.

export type AnalysisModeCount = {
  mode: AnalysisTextMode;
  articleCount: number;
  clusteredCount: number;
};

export type CorpusCounts = {
  analysisModes: AnalysisModeCount[];
  stories: { total: number; curated: number; insideRecencyWindow: number };
  assignments: { autoAccepted: number; pendingReview: number; unassigned: number };
  publishers: number;
  entities: number;
  entityEdges: number;
  mergeProposalsOutstanding: number;
  // Users by role, active and inactive — an operator sees at a glance how much
  // of each role is currently able to sign in.
  users: { role: UserRole; active: number; inactive: number }[];
  recencyWindowHours: number;
};

const CACHE_KEY = "tessera:corpus-counts:v1";

export async function loadCorpusCounts(): Promise<CorpusCounts> {
  const cached = await cacheGet<CorpusCounts>(CACHE_KEY);
  if (cached) return cached;

  // Articles by analysis text mode, each with how many are clustered (an
  // accepted membership — the one predicate every reader surface tests, so
  // "clustered" on this panel means "in a Story a reader can reach").
  const modeRows: { mode: AnalysisTextMode; articleCount: number; clusteredCount: number }[] =
    await AppDataSource.query(
      `SELECT "analysisTextMode" AS mode, COUNT(*)::int AS "articleCount",
              COUNT(*) FILTER (WHERE ${acceptedMembership("articles")})::int AS "clusteredCount"
         FROM "articles" GROUP BY "analysisTextMode"`,
    );
  // Every mode present with a zero, not only the ones with rows: a missing rung
  // would read as "not measured" when it means "none".
  const byMode = new Map(modeRows.map((row) => [row.mode, row]));
  const analysisModes: AnalysisModeCount[] = ANALYSIS_TEXT_MODES.map((mode) => ({
    mode,
    articleCount: Number(byMode.get(mode)?.articleCount ?? 0),
    clusteredCount: Number(byMode.get(mode)?.clusteredCount ?? 0),
  }));

  const storyRows: { total: number; curated: number; insideRecencyWindow: number }[] = await AppDataSource.query(
    `SELECT COUNT(*)::int AS total,
            COUNT(*) FILTER (WHERE "id" IN (SELECT DISTINCT "storyId" FROM "articles" WHERE "analysisTextMode" = 'manual_fixture' AND "storyId" IS NOT NULL))::int AS curated,
            COUNT(*) FILTER (WHERE "lastSeenAt" >= now() - ($1 * interval '1 hour'))::int AS "insideRecencyWindow"
       FROM "stories"`,
    [RECENCY_WINDOW_HOURS],
  );

  const assignmentRows: { autoAccepted: number; pendingReview: number; unassigned: number }[] =
    await AppDataSource.query(
      `SELECT COUNT(*) FILTER (WHERE "storyAssignmentStatus" = 'auto_accepted')::int AS "autoAccepted",
              COUNT(*) FILTER (WHERE "storyAssignmentStatus" = 'pending_review')::int AS "pendingReview",
              COUNT(*) FILTER (WHERE "storyId" IS NULL)::int AS unassigned
         FROM "articles"`,
    );

  const userRows: { role: UserRole; active: boolean; n: number }[] = await AppDataSource.query(
    `SELECT "role", "active", COUNT(*)::int AS n FROM "users" GROUP BY "role", "active"`,
  );
  // Every role present with zeros, not only the ones with rows, so the panel
  // never has to decide whether a missing role means zero or means unknown.
  const users: CorpusCounts["users"] = USER_ROLES.map((role) => ({
    role,
    active: Number(userRows.find((row) => row.role === role && row.active)?.n ?? 0),
    inactive: Number(userRows.find((row) => row.role === role && !row.active)?.n ?? 0),
  }));

  const counts: CorpusCounts = {
    analysisModes,
    stories: {
      total: Number(storyRows[0]?.total ?? 0),
      curated: Number(storyRows[0]?.curated ?? 0),
      insideRecencyWindow: Number(storyRows[0]?.insideRecencyWindow ?? 0),
    },
    assignments: {
      autoAccepted: Number(assignmentRows[0]?.autoAccepted ?? 0),
      pendingReview: Number(assignmentRows[0]?.pendingReview ?? 0),
      unassigned: Number(assignmentRows[0]?.unassigned ?? 0),
    },
    publishers: Number((await AppDataSource.query(`SELECT COUNT(*)::int AS n FROM "publishers"`))[0].n),
    entities: Number((await AppDataSource.query(`SELECT COUNT(*)::int AS n FROM "entities"`))[0].n),
    entityEdges: Number((await AppDataSource.query(`SELECT COUNT(*)::int AS n FROM "entity_edges"`))[0].n),
    mergeProposalsOutstanding: Number(
      (await AppDataSource.query(`SELECT COUNT(*)::int AS n FROM "entity_merge_proposals"`))[0].n,
    ),
    users,
    recencyWindowHours: RECENCY_WINDOW_HOURS,
  };

  // Short TTL: an operator reading the panel wants the corpus as it stands, not
  // as it stood an hour ago — but a page load must not pay four grouped counts
  // over 40k rows.
  await cacheSet(CACHE_KEY, counts, ttlFromEnv("CORPUS_COUNTS_CACHE_TTL_SECONDS", 60));
  return counts;
}
