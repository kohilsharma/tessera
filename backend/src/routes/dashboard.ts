import { Router } from "express";
import { AppDataSource } from "../data-source";
import { User, USER_ROLES, UserRole } from "../entities/User";
import { IntelligenceBrief } from "../entities/IntelligenceBrief";
import { ClusteringRun } from "../entities/ClusteringRun";
import { EntityResolutionRun } from "../entities/EntityResolutionRun";
import { IngestionConnector } from "../entities/IngestionConnector";
import { IngestionRun } from "../entities/IngestionRun";
import { Publisher, type PublisherLeaning } from "../entities/Publisher";
import { PromptTemplate } from "../entities/PromptTemplate";
import { Story } from "../entities/Story";
import type { StoryCategory } from "../entities/Story";
import { loadStudySummary } from "../flashcards/deck";
import { asyncHandler } from "../middleware/asyncHandler";
import { requireAuth } from "../middleware/requireAuth";
import { requireRole } from "../middleware/requireRole";
import { MAX_REQUESTED_CLAIMS, MIN_SURVIVING_CLAIMS } from "../generation/config";
import { comparableStories } from "../generation/evidence";
import { toPublicIngestionRun } from "../lib/ingestionRunView";
import { toPublicLeaning } from "../lib/publisherLeaning";
import { buildCoverageSpectrum } from "../lib/coverageSpectrum";
import { loadCorpusCounts } from "../lib/corpusCounts";
import { paginate } from "../lib/listQuery";
import { acceptedMembership } from "../lib/storyMembership";
import { WatchlistItem } from "../entities/WatchlistItem";
import { quotesResult } from "../market";
import { tickerStoryStats } from "../market/storyMarket";

export const dashboardRouter = Router();
const WATCHLIST_DASHBOARD_LIMIT = 50;

// Deep enough to tell a feed that has been failing all morning from one that
// failed once; shallow enough that the Admin payload has a fixed ceiling.
const RECENT_INGESTION_RUNS = 20;

// The clustering history is read the same way and capped for the same reason. Its
// own constant because the two registers are read differently: a feed's runs are
// diagnosed per connector, a clustering pass is one series.
const RECENT_CLUSTERING_RUNS = 20;

// And the resolution history the same way again (#66). Its own constant beside the
// other two rather than one shared depth: they are three separate series an operator
// reads for three different reasons, and a shared knob would tie their depths together
// for no reason other than that they happen to agree today.
const RECENT_ENTITY_RESOLUTION_RUNS = 20;

// #57: prompt versions are not capped the way the run histories beside them are — a
// version exists only because an operator created it, so the list grows at human rate,
// not corpus rate. And it has to be whole: a past run's promptVersion is traceable only
// while the label it names is still readable somewhere, and this is the only surface
// that reads them.

// ADR-0004: Student and Investor are genuinely distinct endpoints/data, not one
// shared shape with a role flag — each route below returns its own field set.
// Student study collections are backed by owned Briefs; Investor sectors are
// the corpus rolled up by category; Admin inspects operator-only rows.
dashboardRouter.get(
  "/dashboard/student",
  requireAuth,
  requireRole("student"),
  asyncHandler(async (req, res) => {
    const [studyCollections, flashcards] = await Promise.all([
      AppDataSource.getRepository(IntelligenceBrief).find({
        where: { ownerId: req.user!.id },
        select: { id: true, title: true, category: true },
        order: { updatedAt: "DESC" },
      }),
      loadStudySummary(req.user!.id),
    ]);
    res.json({ role: "student", studyCollections, flashcards });
  }),
);

// The Investor surface is market context over the corpus (CONTEXT.md: Investor
// = "watchlist/sectors"). Sectors are the Story category vocabulary rolled up
// with live coverage counts — real data from the Phase-1 schema, and a shape
// the Student endpoint never returns. A saved, per-user watchlist needs its own
// entity and lands with the Investor generation features (ADR-0021).
dashboardRouter.get(
  "/dashboard/investor",
  requireAuth,
  requireRole("investor"),
  asyncHandler(async (req, res) => {
    const sectors = await AppDataSource.getRepository(Story)
      .createQueryBuilder("story")
      .select("story.category", "category")
      .addSelect("COUNT(DISTINCT story.id)", "storyCount")
      .addSelect("COUNT(article.id)", "articleCount")
      // Accepted members only (#50), as on browse: a rollup counting proposals
      // would state coverage no Investor can reach.
      .leftJoin("story.articles", "article", acceptedMembership("article"))
      .groupBy("story.category")
      .orderBy("story.category", "ASC")
      .getRawMany<{ category: StoryCategory; storyCount: string; articleCount: string }>();

    const sectorMap = new Map<string, { storyCount: number; articleCount: number }>(sectors.map((row) => [row.category, { storyCount: Number(row.storyCount), articleCount: Number(row.articleCount) }]));
    const [watchlist, watchlistTotal] = await Promise.all([
      AppDataSource.getRepository(WatchlistItem).find({ where: { ownerId: req.user!.id }, order: { createdAt: "ASC" }, take: WATCHLIST_DASHBOARD_LIMIT }),
      AppDataSource.getRepository(WatchlistItem).count({ where: { ownerId: req.user!.id } }),
    ]);
    const tickerQuotes = await quotesResult(watchlist.filter((item) => item.kind === "ticker").map((item) => item.value));
    // How much reporting stands behind each tracked Ticker (chapter 06 item 3):
    // the Stories it resolves to, and when the newest of them last changed
    // membership. Same join as the Story market panel, so the numbers cannot
    // disagree with the panel a row opens into.
    const tickerStats = await tickerStoryStats(watchlist.filter((item) => item.kind === "ticker").map((item) => item.value));
    // The composition a tracked sector's reporting is read through: how many of
    // its Stories carry a completed analysis, and the coverage spectrum over its
    // accepted articles — the same buildCoverageSpectrum /stories draws with.
    const trackedSectors = watchlist.filter((item) => item.kind === "sector").map((item) => item.value);
    const [analysedByCategory, leaningByCategory] = await Promise.all([
      trackedSectors.length
        ? AppDataSource.query(
            `SELECT s."category", COUNT(DISTINCT gr."storyId")::int AS "analysedCount"
               FROM "generation_runs" gr
               JOIN "stories" s ON s."id" = gr."storyId"
              WHERE gr."status" = 'completed' AND s."category" = ANY($1)
              GROUP BY s."category"`,
            [trackedSectors],
          )
        : [],
      trackedSectors.length
        ? AppDataSource.query(
            `SELECT s."category", p."leaning", COUNT(*)::int AS "articleCount"
               FROM "articles" a
               JOIN "stories" s ON s."id" = a."storyId"
               JOIN "publishers" p ON p."id" = a."publisherId"
              WHERE ${acceptedMembership("a")} AND s."category" = ANY($1)
              GROUP BY s."category", p."leaning"`,
            [trackedSectors],
          )
        : [],
    ] as [{ category: string; analysedCount: number }[], { category: string; leaning: PublisherLeaning | null; articleCount: number }[]]);
    const analysedMap = new Map(analysedByCategory.map((row) => [row.category, Number(row.analysedCount)]));
    const sectorCoverage = (category: string) => {
      const rows = leaningByCategory.filter((row) => row.category === category);
      // Counts re-expanded into the article rows buildCoverageSpectrum takes,
      // so the sector summary is the one calculation and not a second one.
      const articles = rows.flatMap((row) =>
        Array.from({ length: Number(row.articleCount) }, () => ({ publisher: { leaning: row.leaning } })),
      );
      return {
        ...(sectorMap.get(category) ?? { storyCount: 0, articleCount: 0 }),
        analysedCount: analysedMap.get(category) ?? 0,
        coverageSpectrum: buildCoverageSpectrum(articles),
      };
    };
    res.json({
      role: "investor",
      watchlistTotal,
      watchlist: watchlist.map((item) => ({
        ...toWatchlistItem(item),
        ...(item.kind === "ticker"
          ? {
              quote: tickerQuotes.get(item.value)?.value ?? null,
              quoteStatus: tickerQuotes.get(item.value)?.status ?? "empty",
              stats: tickerStats.get(item.value) ?? { storyCount: 0, lastUpdatedAt: null },
            }
          : { coverage: sectorCoverage(item.value) }),
      })),
      sectors: sectors.map((row) => ({
        category: row.category,
        storyCount: Number(row.storyCount),
        articleCount: Number(row.articleCount),
      })),
      comparableStories: await comparableStories(),
    });
  }),
);

function toWatchlistItem(item: WatchlistItem) {
  return { id: item.id, kind: item.kind, value: item.value, createdAt: item.createdAt };
}

// ADR-0004's Admin surface is connectors / clustering review / generation
// inspection. Connectors and Publishers exist and are seed-only in Phase 1, so
// the dashboard inspects them read-only; clustering and generation review join
// it with the tickets that create their entities.
// The admin console's publishers register, paginated server-side (chapter 07
// item 5): 4,540 rows with a per-row relation count was the browser lag. Same
// default as every other list — 20, per the plan's page-size rule — and the
// corpus-wide article-count max comes along so the measure bars stay comparable
// across pages rather than resizing to each page's own widest row.
const PUBLISHERS_PAGE_SIZE = 20;

dashboardRouter.get(
  "/dashboard/admin",
  requireAuth,
  requireRole("admin"),
  asyncHandler(async (req, res) => {
    // The one filter the register offers (chapter 07 item 5): a name fragment,
    // ILIKE, so a 4,540-row list is narrowed by typing rather than scrolled. A
    // bad page is refused the way the shared list contract would refuse it, so
    // the console's paging params behave like every list's. The param names are
    // the console request's own (`publishersQ`, `publishersPage`) because this
    // is one register of a payload, not a list endpoint with its own vocabulary.
    const page = Number(req.query.publishersPage ?? 1);
    const q = typeof req.query.publishersQ === "string" ? req.query.publishersQ.trim() : "";
    if (!Number.isInteger(page) || page < 1) {
      res.status(422).json({ error: "publishersPage must be a positive integer" });
      return;
    }
    // The corpus-wide article-count max, straight from the same count the
    // register's rows carry: one grouped query over all publishers, so a bar's
    // length means the same thing on every page.
    const widestRow = await AppDataSource.query(
      `SELECT COALESCE(MAX(count), 0)::int AS max FROM (SELECT publisher.id, COUNT(article.id) AS count FROM "publishers" publisher LEFT JOIN "articles" article ON article."publisherId" = publisher."id" GROUP BY publisher.id) per_publisher`,
    );
    const corpusWidest = Number(widestRow[0].max);

    // Chapter 07 item 5: through the shared `paginate()` (lib/listQuery.ts), the
    // mechanism every paginated list here reads — one query for the page and
    // its total, with the primary-key tiebreaker the helper adds.
    const publishersPage = await paginate(
      AppDataSource.getRepository(Publisher)
        .createQueryBuilder("publisher")
        .loadRelationCountAndMap("publisher.articleCount", "publisher.articles")
        .orderBy("publisher.name", "ASC")
        .andWhere(q ? "publisher.name ILIKE :q" : "TRUE", { q: `%${q}%` }),
      page,
      PUBLISHERS_PAGE_SIZE,
    );
    const publishers = publishersPage.items as (Publisher & { articleCount?: number })[];
    const publisherTotal = publishersPage.total;

    // #57: newest first, and the current one marked. Prior versions are retained, so an
    // Admin reading a past run's promptVersion can find the parameters that wrote it.
    // Bounded since chapter 07 item 5 in the same pass as publishers, because
    // unbounded is unbounded even at human rate.
    const promptTemplates = await AppDataSource.getRepository(PromptTemplate).find({
      order: { createdAt: "DESC" },
      take: 100,
    });
    // Chapter 07 item 7: how many GenerationRuns reference each version — the
    // useful number on a detail sheet, and the one that says what activating or
    // ignoring a version would reach. Counted here in one grouped query rather
    // than per row.
    const runCountRows = await AppDataSource.query(
      `SELECT "promptVersion", COUNT(*)::int AS "generationRuns"
         FROM "generation_runs" WHERE "promptVersion" = ANY($1)
         GROUP BY "promptVersion"`,
      [promptTemplates.map((template) => template.version)],
    );
    const generationRunCounts = new Map<string, number>(
      (runCountRows as { promptVersion: string; generationRuns: number }[]).map((row) => [
        row.promptVersion,
        Number(row.generationRuns),
      ]),
    );
    const rows = await AppDataSource.getRepository(User)
      .createQueryBuilder("user")
      .select("user.role", "role")
      .addSelect("COUNT(*)", "count")
      .groupBy("user.role")
      .getRawMany<{ role: UserRole; count: string }>();

    // Every role present with a zero, not just the ones with rows, so the client
    // never has to decide whether a missing key means zero or means unknown.
    const userCounts = Object.fromEntries(USER_ROLES.map((role) => [role, 0])) as Record<UserRole, number>;
    for (const row of rows) userCounts[row.role] = Number(row.count);

    const connectors = await AppDataSource.getRepository(IngestionConnector).find({
      select: { id: true, name: true, kind: true, endpoint: true, feedProvidesFullText: true, enabled: true },
      order: { name: "ASC" },
    });

    // ADR-0024: run history is read from Postgres, never from the queue, so this
    // panel renders whether or not the worker (#42) is running. Newest first, and
    // capped — an operator diagnosing a feed reads the last few runs, and an
    // unbounded history would grow the Admin payload without bound.
    const ingestionRuns = await AppDataSource.getRepository(IngestionRun).find({
      order: { startedAt: "DESC" },
      take: RECENT_INGESTION_RUNS,
    });

    // Chapter 07 item 4: whether each run's counts have rows to land on. The
    // drill-down reads the run's own linkage with no membership filter, so a
    // run with linked rows lands on exactly them; a run with none — every run
    // before the linkage migration — is stated as unattributable rather than
    // linked, which is the "wrong list" a clickable number must never open.
    const linkedRows = await AppDataSource.query(
      `SELECT "ingestionRunId" AS id, COUNT(*)::int AS inserted
         FROM "articles" WHERE "ingestionRunId" = ANY($1::uuid[]) GROUP BY "ingestionRunId"
       UNION ALL
       SELECT "runId" AS id, COUNT(*)::int AS enriched FROM "ingestion_run_enrichments" WHERE "runId" = ANY($1::uuid[]) GROUP BY "runId"`,
      [ingestionRuns.map((run) => run.id)],
    );
    const linkedCounts = new Map<string, { inserted: number; enriched: number }>();
    for (const row of linkedRows as { id: string; inserted?: number; enriched?: number }[]) {
      const entry = linkedCounts.get(row.id) ?? { inserted: 0, enriched: 0 };
      linkedCounts.set(row.id, {
        inserted: entry.inserted + (row.inserted ?? 0),
        enriched: entry.enriched + (row.enriched ?? 0),
      });
    }

    // ADR-0026: the same rule as ingestion history — read from Postgres, never the
    // queue, so this register renders with the worker stopped. Served whole: every
    // column on a ClusteringRun is a count an operator reads, so there is nothing
    // to project away.
    const clusteringRuns = await AppDataSource.getRepository(ClusteringRun).find({
      order: { startedAt: "DESC" },
      take: RECENT_CLUSTERING_RUNS,
    });

    // #66: the third run history, on the same terms — Postgres, never the queue, so
    // this register renders with the worker stopped, and served whole because every
    // column on it is a count an operator reads.
    const entityResolutionRuns = await AppDataSource.getRepository(EntityResolutionRun).find({
      order: { startedAt: "DESC" },
      take: RECENT_ENTITY_RESOLUTION_RUNS,
    });

    res.json({
      role: "admin",
      userCounts,
      // Chapter 07 item 8: the corpus as counts, cached briefly. User counts
      // stay separate — they are one query with no grouping, and the panel's
      // cache must not be invalidated by account churn.
      corpusCounts: await loadCorpusCounts(),
      connectors,
      ingestionRuns: ingestionRuns.map((run) => {
        const linked = linkedCounts.get(run.id) ?? { inserted: 0, enriched: 0 };
        return {
          ...toPublicIngestionRun(run),
          // Chapter 07 item 4: false where the counts have no rows to land on —
          // the UI then states "unattributable" instead of linking.
          articlesLinked: linked.inserted > 0 || linked.enriched > 0,
        };
      }),
      clusteringRuns,
      entityResolutionRuns,
      promptClaimCountRange: { min: MIN_SURVIVING_CLAIMS, max: MAX_REQUESTED_CLAIMS },
      promptTemplates: promptTemplates.map((template) => ({
        id: template.id,
        version: template.version,
        params: template.params,
        isCurrent: template.isCurrent,
        createdAt: template.createdAt,
        // Chapter 07 item 7: the runs this version wrote, so a detail sheet can
        // state what tuning reaches. Matched on the version label because that
        // is what a run records.
        generationRunCount: generationRunCounts.get(template.version) ?? 0,
      })),
      // Chapter 07 item 5: the register's own page of the corpus, with the whole
      // corpus's facts beside it — the total and the widest coverage, so the
      // measure bars stay comparable from page to page and the folio states
      // how much of the list this page holds.
      publishers: {
        page,
        pageSize: PUBLISHERS_PAGE_SIZE,
        total: publisherTotal,
        totalPages: Math.max(1, Math.ceil(publisherTotal / PUBLISHERS_PAGE_SIZE)),
        // The corpus-wide max the measure bars are sized against: a max over the
        // page alone would make bar lengths change as you page, and the bars
        // exist to be compared.
        corpusWidestArticleCount: corpusWidest,
        q,
        items: (publishers as (Publisher & { articleCount?: number })[]).map((publisher) => ({
          id: publisher.id,
          name: publisher.name,
          domain: publisher.domain,
          // CONTEXT.md "Terms Class" (#40): assigned by hand over a `licensed` default
          // since ADR-0032, so an operator has to be able to see which sources someone
          // has narrowed and which are still where the connector left them.
          termsClass: publisher.termsClass,
          // CONTEXT.md "Publisher Leaning" (#85): a third party's published rating,
          // never Tessera's. Served through `toPublicLeaning` rather than as the two
          // raw columns, so the credit AllSides' licence asks for travels with the
          // rating and no console can render one without the other. `null` for a
          // publisher AllSides has not rated, which is most of them.
          leaning: toPublicLeaning(publisher),
          articleCount: publisher.articleCount ?? 0,
        })),
      },
    });
  }),
);
