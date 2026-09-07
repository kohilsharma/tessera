import { Router } from "express";
import { AppDataSource } from "../data-source";
import type { PublisherLeaning } from "../entities/Publisher";
import { asyncHandler } from "../middleware/asyncHandler";
import { requireAuth } from "../middleware/requireAuth";
import { acceptedMembership } from "../lib/storyMembership";
import { toPublicLeaning } from "../lib/publisherLeaning";

export const publishersRouter = Router();

// The typeahead behind the Publisher filter on /stories and /articles. A select
// cannot work here: the corpus holds ~4,540 publisher rows, and a dropdown of
// that is the same mistake as an unbounded admin register. So the endpoint
// answers a prefix query with at most ten names.
//
// Only publishers with accepted Story membership are suggested. Suggesting a
// firehose-only outlet would offer a filter that matches nothing a reader can
// open, and the count beside each name says which filter narrows the most.
publishersRouter.get(
  "/publishers",
  requireAuth,
  asyncHandler(async (req, res) => {
    const q = String(req.query.q ?? "").trim();
    const rows: {
      id: string;
      name: string;
      domain: string;
      leaning: PublisherLeaning | null;
      leaningSource: string | null;
      acceptedArticleCount: number;
    }[] = await AppDataSource.query(
      `SELECT p."id", p."name", p."domain", p."leaning", p."leaningSource",
              COUNT(a."id")::int AS "acceptedArticleCount"
         FROM "publishers" p
         JOIN "articles" a ON a."publisherId" = p."id"
                           AND a."storyId" IS NOT NULL
                           AND ${acceptedMembership("a")}
        WHERE p."name" ILIKE $1
        GROUP BY p."id"
        ORDER BY "acceptedArticleCount" DESC, p."name" ASC
        LIMIT 10`,
      [`%${q}%`],
    );
    res.json({
      items: rows.map(({ leaning, leaningSource, ...publisher }) => ({
        ...publisher,
        // The same shape a leaning leaves the API in everywhere else: the rating
        // and its source together, or nothing.
        leaning: toPublicLeaning({ leaning, leaningSource }),
      })),
    });
  }),
);
