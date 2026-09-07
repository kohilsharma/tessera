import { Router } from "express";
import { AppDataSource } from "../data-source";
import { ANALYSIS_TEXT_MODES, Article } from "../entities/Article";
import { Story } from "../entities/Story";
import { asyncHandler } from "../middleware/asyncHandler";
import { requireAuth } from "../middleware/requireAuth";
import { mayServeText } from "../entities/Publisher";
import { toPublicArticle } from "../lib/articleView";
import { paginate, parseListQuery, parseReaderFilters, toEnvelope } from "../lib/listQuery";
import { LEANINGS_BY_BAND, toPublicLeaning } from "../lib/publisherLeaning";
import { ACCEPTED_ASSIGNMENT, acceptedMembership } from "../lib/storyMembership";
import { isUuid } from "../lib/uuid";

export const articlesRouter = Router();

// The article index, added *inside* ADR-0022's invariant rather than around it:
// every row is an accepted Story member, through the one predicate every reader
// path tests, so the 40,000 bodyless firehose rows stay invisible by
// construction and what is listed is the ~90 articles a reader can actually open.
articlesRouter.get(
  "/articles",
  requireAuth,
  asyncHandler(async (req, res) => {
    const parsed = parseListQuery(req.query as Record<string, unknown>, {
      allowedSortBy: ["publishedAt"],
      defaultSortBy: "publishedAt",
    });
    if (!parsed.ok) {
      res.status(422).json({ error: parsed.error });
      return;
    }
    const { page, pageSize, sortBy, sortDir, dateFrom, dateTo } = parsed.value;
    const reader = parseReaderFilters(req.query as Record<string, unknown>);
    if (!reader.ok) {
      res.status(422).json({ error: reader.error });
      return;
    }
    let textMode: (typeof ANALYSIS_TEXT_MODES)[number] | undefined;
    if (req.query.textMode !== undefined) {
      const raw = String(req.query.textMode);
      if ((ANALYSIS_TEXT_MODES as readonly string[]).includes(raw)) {
        textMode = raw as (typeof ANALYSIS_TEXT_MODES)[number];
      } else {
        res.status(422).json({ error: `textMode must be one of: ${ANALYSIS_TEXT_MODES.join(", ")}` });
        return;
      }
    }

    const qb = AppDataSource.getRepository(Article)
      .createQueryBuilder("article")
      // The inner join is the invariant: an Article with no accepted Story
      // membership is not a public record, and it is absent from this list for
      // the same reason it 404s below.
      .innerJoinAndSelect("article.publisher", "publisher")
      .innerJoinAndSelect("article.story", "story")
      .where(acceptedMembership("article"))
      .orderBy(`article.${sortBy}`, sortDir === "asc" ? "ASC" : "DESC");

    if (dateFrom) qb.andWhere(`article."publishedAt" >= :dateFrom`, { dateFrom });
    if (dateTo) qb.andWhere(`article."publishedAt" <= :dateTo`, { dateTo });
    if (reader.value.publisherId) qb.andWhere(`article."publisherId" = :publisherId`, { publisherId: reader.value.publisherId });
    if (reader.value.leaning) {
      qb.andWhere(`publisher."leaning" IN (:...leanings)`, { leanings: LEANINGS_BY_BAND[reader.value.leaning] });
    }
    if (textMode) qb.andWhere(`article."analysisTextMode" = :textMode`, { textMode });

    const { items, total } = await paginate(qb, page, pageSize);
    res.json(
      toEnvelope(
        items.map((article) => ({
          ...toPublicArticle(article),
          // The leaning is a third party's claim about the publisher, in the one
          // shape it may leave the API in — rating and source together, or null.
          publisherLeaning: toPublicLeaning(article.publisher),
          story: { id: article.story!.id, slug: article.story!.slug, title: article.story!.title },
        })),
        page,
        pageSize,
        total,
      ),
    );
  }),
);

articlesRouter.get(
  "/articles/:id",
  requireAuth,
  asyncHandler(async (req, res) => {
    if (!isUuid(req.params.id)) {
      res.status(404).json({ error: "Article not found" });
      return;
    }

    const article = await AppDataSource.getRepository(Article).findOne({
      where: { id: req.params.id },
      relations: { publisher: true, story: true },
    });
    // An Unclustered Article (CONTEXT.md) is not a public record: everything
    // ingestion produces has no Story until Phase 3 clusters it, and this
    // endpoint's response is shaped around the Story it belongs to. 404 rather
    // than a partial record — a 200 with a null Story would make "not clustered
    // yet" look like a public state, and dereferencing the absent Story below
    // would be a 500.
    // A pending Story Assignment (#50) is the same non-record for the same
    // reason: it has a Story, but nobody has decided it is the right one, so
    // serving it would put a machine's borderline guess in front of a reader.
    if (!article || !article.story || article.storyAssignmentStatus !== ACCEPTED_ASSIGNMENT) {
      res.status(404).json({ error: "Article not found" });
      return;
    }

    // Chapter 04 item 9: the rail's related Stories. "Related" is a real
    // relationship here, not a guess: other accepted Stories this Article's
    // Publisher also covers, most recently reported first, capped at what the
    // rail can show. The membership predicate is the same one every reader path
    // tests, so a pending-only Story stays off the rail the way it stays off the
    // index.
    const relatedStories = await AppDataSource.getRepository(Story)
      .createQueryBuilder("story")
      .innerJoin("story.articles", "article")
      .where("article.\"publisherId\" = :publisherId", { publisherId: article.publisherId })
      .andWhere("story.id != :storyId", { storyId: article.story!.id })
      .andWhere(acceptedMembership("article"))
      .orderBy("story.lastSeenAt", "DESC")
      // `take`, not `limit`: the join fans one Story out over its Articles, and
      // `limit` would cap the rows before they collapse back to Stories.
      .take(5)
      .getMany();

    const publicArticle = toPublicArticle(article);

    res.json({
      ...publicArticle,
      // The Publisher's own rights class, so the page can name the rule that
      // governed what it serves rather than gesturing at "a classification".
      publisher: { ...publicArticle.publisher, termsClass: article.publisher.termsClass },
      // CONTEXT.md "Terms Class" (#40): the Publisher's rights class decides
      // whether its text may be served, so rights enforcement is one rule in one
      // place. Since ADR-0032 the default class clears it, so this is where a
      // reader who asks "says who?" actually reads the reporting; a publisher
      // reclassified by hand is what puts the gate back.
      analysisText: mayServeText(article.publisher.termsClass, article.analysisTextMode)
        ? article.analysisText
        : null,
      // CONTEXT.md "Publisher Leaning" (#85). A top-level key rather than a field
      // inside `publisher`: it is a third party's claim *about* this publisher,
      // not a property of Tessera's record of it, and the shape says so. Null
      // where AllSides has published no rating — the reader is told that, never
      // shown a guess.
      publisherLeaning: toPublicLeaning(article.publisher),
      story: { id: article.story.id, slug: article.story.slug, title: article.story.title },
      relatedStories: relatedStories.map((related) => ({
        id: related.id,
        slug: related.slug,
        title: related.title,
      })),
    });
  }),
);
