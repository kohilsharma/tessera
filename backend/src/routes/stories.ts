import { Router } from "express";
import { AppDataSource } from "../data-source";
import { Article } from "../entities/Article";
import { EvidenceSet } from "../entities/EvidenceSet";
import { GenerationRun } from "../entities/GenerationRun";
import { ClusteringRun } from "../entities/ClusteringRun";
import { IntelligenceBrief } from "../entities/IntelligenceBrief";
import { StoryMergeRecord } from "../entities/StoryMergeRecord";
import { Story, STORY_CATEGORIES } from "../entities/Story";
import { asyncHandler } from "../middleware/asyncHandler";
import { requireAuth } from "../middleware/requireAuth";
import { requireRole } from "../middleware/requireRole";
import { toPublicArticle } from "../lib/articleView";
import { paginate, parseListQuery, parseReaderFilters, toEnvelope } from "../lib/listQuery";
import { ACCEPTED_ASSIGNMENT, acceptedMembership } from "../lib/storyMembership";
import { LEANINGS_BY_BAND } from "../lib/publisherLeaning";
import { isUuid } from "../lib/uuid";
import { buildTimeline, toTimelineEvents } from "../timeline/buildTimeline";
import { buildCoverageSpectrum, type CoverageSpectrum } from "../lib/coverageSpectrum";
import { toPublicStory } from "../lib/storyView";
import { loadStoryMarket } from "../market/storyMarket";
import { generateMarketRead } from "../market/marketRead";
import { evidenceFromArticles, freezeEvidence } from "../generation/evidence";
import { createSynthesisProvider, synthesisProviderIdentity } from "../synthesis";

export const storiesRouter = Router();

function storyRepo() {
  return AppDataSource.getRepository(Story);
}

storiesRouter.get(
  "/stories",
  requireAuth,
  asyncHandler(async (req, res) => {
    const parsed = parseListQuery(req.query as Record<string, unknown>, {
      // lastUpdatedAt is the default: a reader opening the list wants what is new,
      // and "new" is a membership change, not the newest article's publish date.
      allowedSortBy: ["lastUpdatedAt", "firstSeenAt", "title"],
      defaultSortBy: "lastUpdatedAt",
      allowedCategories: STORY_CATEGORIES,
    });
    if (!parsed.ok) {
      res.status(422).json({ error: parsed.error });
      return;
    }
    const { page, pageSize, sortBy, sortDir, category, dateFrom, dateTo } = parsed.value;
    const reader = parseReaderFilters(req.query as Record<string, unknown>);
    if (!reader.ok) {
      res.status(422).json({ error: reader.error });
      return;
    }
    // "Stories worth opening" as a filter: has the pipeline already written an
    // analysis of this Story? "false" inverts it, so the control can also find the
    // ones analysis has not reached.
    let hasAnalysis: boolean | undefined;
    if (req.query.hasAnalysis !== undefined) {
      if (req.query.hasAnalysis === "true" || req.query.hasAnalysis === "false") {
        hasAnalysis = req.query.hasAnalysis === "true";
      } else {
        res.status(422).json({ error: "hasAnalysis must be 'true' or 'false'" });
        return;
      }
    }

    // Chapter 07 item 4: the run drill-down. A clustering run's `storiesCreated`
    // lands on the Stories it seeded, through the run id the Story already
    // carries. Admin-facing in practice, but a Story the filter matches is one
    // every reader can already reach, so no gate is needed beyond membership.
    let clusteringRunId: string | undefined;
    if (req.query.clusteringRunId !== undefined) {
      const raw = String(req.query.clusteringRunId);
      if (isUuid(raw)) clusteringRunId = raw;
      else {
        res.status(422).json({ error: "clusteringRunId must be a clustering run id" });
        return;
      }
    }

    const qb = storyRepo()
      .createQueryBuilder("story")
      // Accepted members only (#50): a pending assignment is invisible to browse,
      // so counting it here would advertise coverage a reader cannot open.
      .loadRelationCountAndMap("story.articleCount", "story.articles", "member", (count) =>
        count.andWhere(acceptedMembership("member")),
      )
      .orderBy(`story.${sortBy}`, sortDir === "asc" ? "ASC" : "DESC");

    // A title fragment, for the Story picker in BriefForm (chapter 04 item 5):
    // typing narrows the index to the Stories whose title matches. ILIKE, so the
    // pick list needs no exact spelling, and it composes with every other filter.
    const q = typeof req.query.q === "string" ? req.query.q.trim() : "";
    if (q) qb.andWhere("story.title ILIKE :q", { q: `%${q}%` });

    if (category) qb.andWhere("story.category = :category", { category });
    if (clusteringRunId) qb.andWhere("story.clusteringRunId = :clusteringRunId", { clusteringRunId });
    // Both bounds test firstSeenAt — a Story is dated by when its coverage began
    // (see Story.firstSeenAt), so the range filters story starts, not overlap.
    if (dateFrom) qb.andWhere(`story."firstSeenAt" >= :dateFrom`, { dateFrom });
    if (dateTo) qb.andWhere(`story."firstSeenAt" <= :dateTo`, { dateTo });
    // The leaning and publisher filters test the same accepted membership the
    // count above does, through the same predicate — a Story proposed-for by a
    // left-leaning outlet is not "covered by" one until an Admin says so.
    if (reader.value.leaning) {
      qb.andWhere(
        `EXISTS (SELECT 1 FROM "articles" fm JOIN "publishers" fp ON fp."id" = fm."publisherId"
                  WHERE fm."storyId" = story.id AND ${acceptedMembership("fm")}
                    AND fp."leaning" IN (:...leanings))`,
        { leanings: LEANINGS_BY_BAND[reader.value.leaning] },
      );
    }
    if (reader.value.publisherId) {
      qb.andWhere(
        `EXISTS (SELECT 1 FROM "articles" fm
                  WHERE fm."storyId" = story.id AND ${acceptedMembership("fm")}
                    AND fm."publisherId" = :publisherId)`,
        { publisherId: reader.value.publisherId },
      );
    }
    if (hasAnalysis !== undefined) {
      qb.andWhere(
        `${hasAnalysis ? "" : "NOT"} EXISTS (SELECT 1 FROM "generation_runs" gr
                  WHERE gr."storyId" = story.id AND gr."status" = 'completed')`,
      );
    }

    const { items, total } = await paginate(qb, page, pageSize);
    const withCount = items as (Story & { articleCount?: number })[];
    const articleRows = withCount.length
      ? await AppDataSource.getRepository(Article).find({
          where: withCount.map((story) => ({ storyId: story.id, storyAssignmentStatus: ACCEPTED_ASSIGNMENT })),
          relations: { publisher: true },
        })
      : [];
    const spectrumByStory = new Map<string, CoverageSpectrum>();
    for (const story of withCount) {
      spectrumByStory.set(story.id, buildCoverageSpectrum(articleRows.filter((article) => article.storyId === story.id)));
    }
    res.json(
      toEnvelope(
        withCount.map((story) => toPublicStory(story, story.articleCount ?? 0, spectrumByStory.get(story.id)!)),
        page,
        pageSize,
        total,
      ),
    );
  }),
);

// Shorter than the frozen row's `excerptOf` snapshot: a market read prompt carries
// indicators beside the reporting, and the reporting half is context for them.
const MARKET_READ_EXCERPT_CHARS = 900;

storiesRouter.post(
  "/stories/:id/market-read",
  requireAuth,
  requireRole("investor"),
  asyncHandler(async (req, res) => {
    if (!isUuid(req.params.id)) {
      res.status(404).json({ error: "Story not found" });
      return;
    }
    const story = await storyRepo().findOneBy({ id: req.params.id });
    if (!story) {
      res.status(404).json({ error: "Story not found" });
      return;
    }
    const market = await loadStoryMarket(story.id);
    if (!market.market?.length) {
      res.status(422).json({ error: "This Story has no usable market data to read" });
      return;
    }
    const articles = await AppDataSource.getRepository(Article).find({
      where: { storyId: story.id, storyAssignmentStatus: ACCEPTED_ASSIGNMENT },
      relations: { publisher: true },
      order: { publishedAt: "ASC" },
      take: 8,
    });
    if (articles.length === 0) {
      res.status(422).json({ error: "This Story has no accepted reporting to read" });
      return;
    }
    const selected = evidenceFromArticles(articles, "centroid_rank");
    const input = {
      storyId: story.id,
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
    const evidenceSet = await freezeEvidence(story.id, selected);
    const provider = createSynthesisProvider();
    const identity = synthesisProviderIdentity();
    const marketRead = await generateMarketRead(provider, input, identity.provider, identity.model, evidenceSet.id);
    if ("refused" in marketRead) {
      res.status(422).json({ error: "This market read was refused before it could be shown", errorCode: marketRead.refused });
      return;
    }
    res.json({ marketRead });
  }),
);

storiesRouter.get(
  "/stories/:id",
  requireAuth,
  asyncHandler(async (req, res) => {
    if (!isUuid(req.params.id)) {
      res.status(404).json({ error: "Story not found" });
      return;
    }

    const story = await storyRepo().findOne({
      where: { id: req.params.id },
      relations: { articles: { publisher: true } },
    });
    if (!story) {
      res.status(404).json({ error: "Story not found" });
      return;
    }

    // CONTEXT.md "Story Assignment": a proposal held for review carries this
    // Story's id but is not part of it until an Admin says so, so it is filtered
    // out of both the list and the count a reader sees.
    const members = story.articles.filter((article) => article.storyAssignmentStatus === ACCEPTED_ASSIGNMENT);
    const market = req.user?.role === "investor" ? await loadStoryMarket(story.id) : undefined;
    const rolePanel = req.user?.role === "admin"
      ? {
          adminPanel: {
            clusteringRun: story.clusteringRunId
              ? await AppDataSource.getRepository(ClusteringRun).findOneBy({ id: story.clusteringRunId })
              : null,
            latestAnalysis: await AppDataSource.getRepository(GenerationRun).findOne({
              where: { storyId: story.id, status: "completed" }, order: { completedAt: "DESC" },
            }),
            mergeHistory: await AppDataSource.getRepository(StoryMergeRecord).find({
              where: { survivorStoryId: story.id }, order: { createdAt: "DESC" }, take: 10,
            }),
            mergeHistoryTotal: await AppDataSource.getRepository(StoryMergeRecord).count({ where: { survivorStoryId: story.id } }),
          },
        }
      : req.user?.role === "student"
        ? {
            studentPanel: {
              collectionCount: await AppDataSource.getRepository(IntelligenceBrief).count({ where: { ownerId: req.user.id } }),
            },
          }
        : {};
    res.json({
      ...toPublicStory(story, members.length, buildCoverageSpectrum(members)),
      articles: members
        .sort((a, b) => a.publishedAt.getTime() - b.publishedAt.getTime())
        .map(toPublicArticle),
      ...(market ? { market: market.market, marketStatus: market.status, marketTotal: market.total } : {}),
      ...rolePanel,
    });
  }),
);

// The Story's timeline: its accepted reporting ordered over time, with the analytical
// events that happened to it on the same axis (#64). Its own endpoint rather than a
// field on Story detail, because it is a different question about the same record —
// and because the register that draws it owns its own request, and so its own four UI
// states, exactly as the Admin console's registers do.
//
// Every reader may read it: it is the corpus' own history, and it carries no body text
// and no claims.
storiesRouter.get(
  "/stories/:id/timeline",
  requireAuth,
  asyncHandler(async (req, res) => {
    if (!isUuid(req.params.id)) {
      res.status(404).json({ error: "Story not found" });
      return;
    }
    const story = await storyRepo().findOne({ where: { id: req.params.id } });
    if (!story) {
      res.status(404).json({ error: "Story not found" });
      return;
    }

    // Accepted members only, by the one predicate every reader surface tests (#50):
    // a proposal is a machine's borderline guess, and a timeline is the record of
    // what this Story *is*, not of what was suggested for it.
    const [articles, evidenceSets, runs] = await Promise.all([
      AppDataSource.getRepository(Article).find({
        where: { storyId: story.id, storyAssignmentStatus: ACCEPTED_ASSIGNMENT },
        relations: { publisher: true },
      }),
      AppDataSource.getRepository(EvidenceSet).find({ where: { storyId: story.id } }),
      // Completed runs only: a failed run produced no analysis, and an axis point for
      // one would put a thing that did not happen on the record's history.
      AppDataSource.getRepository(GenerationRun).find({ where: { storyId: story.id, status: "completed" } }),
    ]);

    res.json(buildTimeline(articles, toTimelineEvents(evidenceSets, runs)));
  }),
);
