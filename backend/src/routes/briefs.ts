import { randomUUID } from "node:crypto";
import { extname } from "node:path";
import { Response, Router } from "express";
import multer from "multer";
import { AppDataSource } from "../data-source";
import { BRIEF_CATEGORIES, DEFAULT_ARTICLE_CAPACITY_LIMIT, IntelligenceBrief } from "../entities/IntelligenceBrief";
import { GenerationRun } from "../entities/GenerationRun";
import { Story, type StoryCategory } from "../entities/Story";
import type { UserRole } from "../entities/User";
import { loadGenerationView } from "../generation/runGeneration";
import { loadReaderRun } from "../generation/readerRun";
import { asyncHandler } from "../middleware/asyncHandler";
import { requireAuth } from "../middleware/requireAuth";
import { requireRole } from "../middleware/requireRole";
import { ACCEPTED_ASSIGNMENT } from "../lib/storyMembership";
import { buildCoverageSpectrum } from "../lib/coverageSpectrum";
import { toPublicStory } from "../lib/storyView";
import { IMAGE_MIME_TYPES, sniffImageType } from "../lib/imageValidation";
import { paginate, parseListQuery, toEnvelope } from "../lib/listQuery";
import { isPgError, PG_CHECK_VIOLATION } from "../lib/pgError";
import { isUuid } from "../lib/uuid";
import { LocalDiskFileStorageProvider } from "../storage/LocalDiskFileStorageProvider";
import type { FileStorageProvider } from "../storage/FileStorageProvider";

export const briefsRouter = Router();

const storage: FileStorageProvider = new LocalDiskFileStorageProvider();

// spec v3 §34.4 "Cover image maximum | 2 MB". Client-claimed mimetype is only a
// fast pre-filter here; sniffImageType() checks the real bytes below.
const MAX_COVER_IMAGE_BYTES = 2 * 1024 * 1024;
const ALLOWED_COVER_IMAGE_MIME_TYPES = new Set(IMAGE_MIME_TYPES);
// Both the mimetype pre-filter and the byte sniff below reject with this same
// message: the client can't tell which gate caught it, and shouldn't need to.
const INVALID_COVER_IMAGE_MESSAGE = "coverImage must be a JPEG, PNG, or WEBP image";

const uploadCoverImage = multer({
  storage: multer.memoryStorage(),
  limits: { fileSize: MAX_COVER_IMAGE_BYTES },
  fileFilter: (_req, file, cb) => {
    if (!ALLOWED_COVER_IMAGE_MIME_TYPES.has(file.mimetype)) {
      cb(new Error(INVALID_COVER_IMAGE_MESSAGE));
      return;
    }
    cb(null, true);
  },
});

// FileStorageProvider.delete is documented best-effort, and every call below is
// cleanup after a DB write that already committed: a failed unlink leaves an
// orphan file on disk, which is not worth failing an otherwise-successful
// request over.
async function deleteQuietly(key: string): Promise<void> {
  try {
    await storage.delete(key);
  } catch {
    /* orphaned file; see FileStorageProvider.delete's best-effort contract */
  }
}

// parseBriefInput mirrors every one of the migration's CHECK constraints, so
// this path is a backstop, not the primary gate — but the acceptance criteria
// calls out "backed by DB constraints" explicitly, so a constraint that does
// fire must still 422.
function isCheckViolation(err: unknown): boolean {
  return isPgError(err, PG_CHECK_VIOLATION);
}

// What a transaction below hands back when it decides not to commit. Carrying
// the status beside the message keeps the two from drifting: re-deriving 404 vs
// 422 by matching on the message turns an edit to that wording into a silent
// change of status code.
type BriefWriteFailure = { status: 404 | 422; message: string };

const BRIEF_NOT_FOUND: BriefWriteFailure = { status: 404, message: "Brief not found" };

function unprocessable(message: string): BriefWriteFailure {
  return { status: 422, message };
}

function briefRepo() {
  return AppDataSource.getRepository(IntelligenceBrief);
}

// The count a Brief carries since chapter 04 item 5: not pinned Articles (the
// join is gone) but the evidence rows of the generation it froze — A1…An.
// Batch form for the index, single form for the record, both from the same join
// so the two can never disagree.
async function evidenceRowCounts(runIds: string[]): Promise<Map<string, number>> {
  if (runIds.length === 0) return new Map();
  const rows: { generationRunId: string; count: number }[] = await AppDataSource.query(
    `SELECT gr."id" AS "generationRunId", COUNT(*)::int AS "count"
     FROM "generation_runs" gr
     LEFT JOIN "evidence_set_articles" esa ON esa."evidenceSetId" = gr."evidenceSetId"
     WHERE gr."id" = ANY($1::uuid[])
     GROUP BY gr."id"`,
    [runIds],
  );
  return new Map(rows.map((row) => [row.generationRunId, Number(row.count)]));
}

async function evidenceRowCount(generationRunId: string | null): Promise<number> {
  if (!generationRunId) return 0;
  const counts = await evidenceRowCounts([generationRunId]);
  return counts.get(generationRunId) ?? 0;
}

// Shared by every write endpoint below that needs to hand back the Brief's
// current state: re-reads it (rather than reusing the pre-write copy) so the
// response always reflects what the write actually committed.
async function respondWithBrief(res: Response, briefId: string) {
  const updated = await briefRepo().findOneOrFail({ where: { id: briefId }, relations: { story: true } });
  res.json(toPublicBrief(updated, await evidenceRowCount(updated.generationRunId)));
}

function toPublicBrief(brief: IntelligenceBrief, articleCount: number) {
  return {
    id: brief.id,
    title: brief.title,
    note: brief.note,
    category: brief.category,
    articleCapacityLimit: brief.articleCapacityLimit,
    coverImageKey: brief.coverImageKey,
    // Points at this router's own guarded route, not at the storage layer: the
    // bytes are owner-only, so they're fetched the same authenticated way as
    // the rest of the Brief (see GET /briefs/:id/cover-image below).
    coverImageUrl: brief.coverImageKey ? `/api/v1/briefs/${brief.id}/cover-image` : null,
    // The Story this Brief is built on (ADR-0002 as rewritten in chapter 04).
    // A summary here; the record (GET /briefs/:id) serves the full public Story
    // with its coverage spectrum, the same shape /stories/:id serves.
    story: { id: brief.story.id, slug: brief.story.slug, title: brief.story.title },
    // The generation this Brief froze, or null for one kept without one (#55). The
    // claims themselves come with the record (GET /briefs/:id below) rather than with
    // a summary — an index of Briefs is not a place to render five analyses.
    generationRunId: brief.generationRunId,
    ownerId: brief.ownerId,
    // The frozen generation's evidence rows (0 without one). The name stays
    // `articleCount` for the client; what it counts changed with the model.
    articleCount,
    createdAt: brief.createdAt,
    updatedAt: brief.updatedAt,
  };
}

type BriefInput = {
  title: string;
  note: string | null;
  category: StoryCategory;
  articleCapacityLimit: number;
};

// `isCreate` widens which fields are required: create needs title+category (note
// and articleCapacityLimit fall back to defaults), update accepts any subset.
// storyId is deliberately not parsed here: create resolves it against the saved
// analysis (or the Stories table) in the route, and PATCH refuses it outright.
function parseBriefInput(
  body: unknown,
  isCreate: boolean,
): { ok: true; value: Partial<BriefInput> } | { ok: false; error: string } {
  const errors: string[] = [];
  const input = (body ?? {}) as Record<string, unknown>;
  const value: Partial<BriefInput> = {};

  if (isCreate || input.title !== undefined) {
    if (typeof input.title !== "string" || input.title.trim().length === 0) {
      errors.push("title is required");
    } else {
      value.title = input.title;
    }
  }

  if (input.note !== undefined) {
    if (input.note !== null && typeof input.note !== "string") errors.push("note must be a string or null");
    else value.note = input.note as string | null;
  } else if (isCreate) {
    value.note = null;
  }

  if (isCreate || input.category !== undefined) {
    if (typeof input.category !== "string" || !BRIEF_CATEGORIES.includes(input.category as StoryCategory)) {
      errors.push(`category must be one of: ${BRIEF_CATEGORIES.join(", ")}`);
    } else {
      value.category = input.category as StoryCategory;
    }
  }

  if (input.articleCapacityLimit !== undefined) {
    if (typeof input.articleCapacityLimit !== "number" || !Number.isInteger(input.articleCapacityLimit) || input.articleCapacityLimit < 1) {
      errors.push("articleCapacityLimit must be a positive integer");
    } else value.articleCapacityLimit = input.articleCapacityLimit;
  } else if (isCreate) {
    value.articleCapacityLimit = DEFAULT_ARTICLE_CAPACITY_LIMIT;
  }

  if (errors.length > 0) return { ok: false, error: errors.join("; ") };
  return { ok: true, value };
}

// #55: what "saving an analysis" pins. The GenerationRun is *referenced*, not copied:
// a run is written once and never edited, so regenerating its Story writes a new run
// and leaves this one — and the Brief pointing at it — exactly as it was. That is the
// whole of "a Brief freezes a specific generation" (ADR-0027).
type SavedAnalysis = { run: GenerationRun; story: Story; articleIds: string[] };

async function loadSavedAnalysis(
  generationRunId: unknown,
  role: UserRole,
): Promise<{ ok: true; value: SavedAnalysis } | { ok: false; error: string }> {
  // The completed-and-under-your-own-Lens rule, shared with the other doors into a
  // past analysis (generation/readerRun.ts): saving is the second one, flashcards
  // (#58) are the third, and the rule is the same at each.
  const reader = await loadReaderRun(generationRunId, role);
  if (!reader.ok) return reader;
  const { run } = reader;
  // The EvidenceSet's Articles, in evidence-id order, which is the order A1…An reads
  // in. Taken from the frozen rows rather than from the Story's membership now: the
  // evidence a Brief rests on is the evidence its analysis cited.
  const rows: { articleId: string; titleSnapshot: string | null }[] = await AppDataSource.query(
    `SELECT "articleId", "titleSnapshot" FROM "evidence_set_articles"
      WHERE "evidenceSetId" = $1 ORDER BY "sourceRank" ASC`,
    [run.evidenceSetId],
  );
  // The exclusion reuse carries for the same reason (see reusableRunId): a set frozen
  // before migration 1755756000000 has no provenance snapshot, and loadGenerationView
  // refuses to render one. Refused here rather than pinned, because a Brief cannot
  // unpin a run and the record would 404-by-500 forever.
  if (rows.some((row) => row.titleSnapshot === null)) {
    return { ok: false, error: "This analysis is missing its frozen provenance and cannot be saved" };
  }
  return { ok: true, value: { run, story: run.story, articleIds: rows.map((row) => row.articleId) } };
}

// Existence and ownership stay in middleware beside authentication/RBAC, while
// remaining separate so another user's Brief is 403 and a missing Brief is 404.
const requireBriefOwner = asyncHandler(async (req, res, next) => {
  if (!isUuid(req.params.id)) {
    res.status(404).json({ error: "Brief not found" });
    return;
  }
  const brief = await briefRepo().findOne({ where: { id: req.params.id } });
  if (!brief) {
    res.status(404).json({ error: "Brief not found" });
    return;
  }
  if (brief.ownerId !== req.user!.id) {
    res.status(403).json({ error: "You do not have access to this Brief" });
    return;
  }
  res.locals.brief = brief;
  next();
});

// Path-scoped, not bare `use(...)`: an unpathed router-level guard runs for every
// request Express routes into this router — including requests for paths this
// router does not serve at all — so it would 403 an Admin on any endpoint mounted
// after briefsRouter in app.ts. Briefs are ADR-0004's Student/Investor artefact;
// this guard has no business outside /briefs.
briefsRouter.use("/briefs", requireAuth, requireRole("student", "investor"));
briefsRouter.use("/briefs/:id", requireBriefOwner);

briefsRouter.get(
  "/briefs",
  asyncHandler(async (req, res) => {
    const parsed = parseListQuery(req.query as Record<string, unknown>, {
      allowedSortBy: ["createdAt", "updatedAt", "title"],
      defaultSortBy: "createdAt",
      allowedCategories: BRIEF_CATEGORIES,
    });
    if (!parsed.ok) {
      res.status(422).json({ error: parsed.error });
      return;
    }
    const { page, pageSize, sortBy, sortDir, category, dateFrom, dateTo } = parsed.value;

    const qb = briefRepo()
      .createQueryBuilder("brief")
      .innerJoinAndSelect("brief.story", "story")
      .where("brief.ownerId = :ownerId", { ownerId: req.user!.id })
      .orderBy(`brief.${sortBy}`, sortDir === "asc" ? "ASC" : "DESC");

    if (category) qb.andWhere("brief.category = :category", { category });
    if (dateFrom) qb.andWhere(`brief."createdAt" >= :dateFrom`, { dateFrom });
    if (dateTo) qb.andWhere(`brief."createdAt" <= :dateTo`, { dateTo });

    const { items, total } = await paginate(qb, page, pageSize);
    const counts = await evidenceRowCounts(
      items.map((brief) => brief.generationRunId).filter((id): id is string => id !== null),
    );
    res.json(
      toEnvelope(
        items.map((brief) => toPublicBrief(brief, brief.generationRunId ? counts.get(brief.generationRunId) ?? 0 : 0)),
        page,
        pageSize,
        total,
      ),
    );
  }),
);

briefsRouter.post(
  "/briefs",
  asyncHandler(async (req, res) => {
    const body = (req.body ?? {}) as Record<string, unknown>;
    // The one field that turns creating a Brief into saving an analysis (#55). Same
    // endpoint, so the Student/Investor guard, the capacity rule and the ownership
    // model above hold on this path without being restated — an Admin is refused here
    // for the same reason they own no other Brief (ADR-0004).
    const requested = body.generationRunId;
    // `null` means what leaving it out means, so a client that round-trips a fetched
    // Brief (whose generationRunId is null) into a create is not refused for it.
    const saved = requested == null ? null : await loadSavedAnalysis(requested, req.user!.role);
    if (saved && !saved.ok) {
      res.status(422).json({ error: saved.error });
      return;
    }
    const analysis = saved?.ok ? saved.value : null;

    // The Story is the other half of the composition, and where it comes from
    // depends on which half the caller brought: saving an analysis fixes the
    // Story (the run's own — a mismatching storyId is a client confusion, not a
    // choice), while a hand-made Brief states it and must point at something.
    let storyId: string;
    if (analysis) {
      storyId = analysis.run.storyId;
      if (body.storyId != null && body.storyId !== storyId) {
        res.status(422).json({ error: "storyId must match the Story this analysis was generated for" });
        return;
      }
    } else {
      if (typeof body.storyId !== "string" || !isUuid(body.storyId)) {
        res.status(422).json({ error: "storyId is required and must be a Story id" });
        return;
      }
      storyId = body.storyId;
      if (!(await AppDataSource.getRepository(Story).findOneBy({ id: storyId }))) {
        res.status(422).json({ error: "storyId must reference an existing Story" });
        return;
      }
    }

    // Saving pre-fills what a hand-made Brief has to state — the Story's own title and
    // category — and anything the caller did send still wins, so this is a pre-fill and
    // not an override.
    const parsed = parseBriefInput(body, analysis === null);
    if (!parsed.ok) {
      res.status(422).json({ error: parsed.error });
      return;
    }
    const input = {
      ...(analysis
        ? {
            title: analysis.story.title,
            category: analysis.story.category,
            note: null,
            articleCapacityLimit: DEFAULT_ARTICLE_CAPACITY_LIMIT,
          }
        : {}),
      ...parsed.value,
    } as BriefInput;

    // #20's capacity, repurposed in chapter 04 item 5: it caps the evidence rows
    // the frozen generation carries. An EvidenceSet is bounded at ten Articles
    // (ADR-0010), so this only fires for a caller who asked for a Brief smaller
    // than the analysis they are saving — refused rather than truncating it,
    // because a Brief holding some of what its claims cite is a Brief whose
    // citations do not resolve.
    if (analysis && analysis.articleIds.length > input.articleCapacityLimit) {
      res.status(422).json({
        error: `articleCapacityLimit cannot be below the ${analysis.articleIds.length} evidence row(s) this analysis carries`,
      });
      return;
    }

    let briefId: string;
    try {
      // save() does not hydrate the story relation, and the response below reads
      // it — re-read rather than hand-assemble the half-loaded entity.
      const created = await briefRepo().save({
        ...input,
        ownerId: req.user!.id,
        storyId,
        generationRunId: analysis?.run.id ?? null,
      });
      briefId = created.id;
    } catch (err) {
      if (!isCheckViolation(err)) throw err;
      res.status(422).json({ error: "Brief violates a database constraint" });
      return;
    }
    const brief = await briefRepo().findOneOrFail({ where: { id: briefId }, relations: { story: true } });
    res.status(201).json(toPublicBrief(brief, analysis?.articleIds.length ?? 0));
  }),
);

briefsRouter.get(
  "/briefs/:id",
  asyncHandler(async (req, res) => {
    const brief = await briefRepo().findOneOrFail({
      where: { id: (res.locals.brief as IntelligenceBrief).id },
      // The Story with its accepted members, so the record can serve the same
      // public Story shape /stories/:id does — coverage spectrum included, which
      // the rail on BriefDetail draws.
      relations: { story: { articles: { publisher: true } } },
    });
    const members = brief.story.articles.filter(
      (article) => article.storyAssignmentStatus === ACCEPTED_ASSIGNMENT,
    );

    res.json({
      ...toPublicBrief(brief, await evidenceRowCount(brief.generationRunId)),
      story: toPublicStory(brief.story, members.length, buildCoverageSpectrum(members)),
      // The frozen claims and their citations, read by the same loader Story detail
      // serves a fresh run through (#53), so a saved analysis renders identically to
      // the one that was saved — and keeps rendering that way after its Story has
      // been analysed again.
      analysis: brief.generationRunId ? await loadGenerationView(brief.generationRunId) : null,
    });
  }),
);

briefsRouter.patch(
  "/briefs/:id",
  asyncHandler(async (req, res) => {
    const brief = res.locals.brief as IntelligenceBrief;

    const body = (req.body ?? {}) as Record<string, unknown>;
    // A Brief's Story is fixed when the Brief is made (chapter 04 item 5): it is
    // not an editable field, and pretending otherwise would strand the frozen
    // generation against a Story it was never generated for.
    if (body.storyId !== undefined) {
      res.status(422).json({ error: "A Brief's Story is fixed when it is made" });
      return;
    }

    const parsed = parseBriefInput(body, false);
    if (!parsed.ok) {
      res.status(422).json({ error: parsed.error });
      return;
    }

    const hasGenerationRunId = Object.prototype.hasOwnProperty.call(body, "generationRunId");
    const requestedGenerationRunId = body.generationRunId;
    const saved = hasGenerationRunId && requestedGenerationRunId !== null
      ? await loadSavedAnalysis(requestedGenerationRunId, req.user!.role)
      : null;
    if (saved && !saved.ok) {
      res.status(422).json({ error: saved.error });
      return;
    }
    const analysis = saved?.ok ? saved.value : null;
    // The run must be of this Brief's own Story: a Brief freezing another Story's
    // analysis would cite evidence its Story never carried.
    if (analysis && analysis.run.storyId !== brief.storyId) {
      res.status(422).json({ error: "A Brief can only freeze an analysis of its own Story" });
      return;
    }

    try {
      const failure = await AppDataSource.transaction<BriefWriteFailure | null>(async (manager) => {
        const lockedBrief = await manager.getRepository(IntelligenceBrief).findOne({
          where: { id: brief.id },
          lock: { mode: "pessimistic_write" },
        });
        if (!lockedBrief) return BRIEF_NOT_FOUND;

        // The lock exists for this pairing: capacity and the frozen run are two
        // fields of one row, and two concurrent PATCHes — one narrowing capacity
        // against the old run, one saving a bigger run against the old capacity —
        // must not interleave into a Brief whose cap is below what it cites.
        const attachedCount = await evidenceRowCount(lockedBrief.generationRunId);
        const capacity = parsed.value.articleCapacityLimit ?? lockedBrief.articleCapacityLimit;
        if (parsed.value.articleCapacityLimit !== undefined) {
          if (parsed.value.articleCapacityLimit < attachedCount) {
            return unprocessable(
              `articleCapacityLimit cannot be below the ${attachedCount} evidence row(s) this Brief's analysis carries`,
            );
          }
        }
        if (analysis && analysis.articleIds.length > capacity) {
          return unprocessable(
            `articleCapacityLimit cannot be below the ${analysis.articleIds.length} evidence row(s) this analysis carries`,
          );
        }

        // TypeORM's update() throws on an empty value object.
        const update = {
          ...parsed.value,
          ...(hasGenerationRunId ? { generationRunId: analysis?.run.id ?? null } : {}),
        };
        if (Object.keys(update).length > 0) {
          await manager.getRepository(IntelligenceBrief).update({ id: brief.id }, update);
        }
        return null;
      });
      if (failure) {
        res.status(failure.status).json({ error: failure.message });
        return;
      }
    } catch (err) {
      if (!isCheckViolation(err)) throw err;
      res.status(422).json({ error: "Brief violates a database constraint" });
      return;
    }
    await respondWithBrief(res, brief.id);
  }),
);

// Registered under /briefs/:id, so requireAuth + requireRole + requireBriefOwner
// (briefsRouter.use above) gate the image bytes exactly like every other field
// of a Brief: CONTEXT.md's "personal and owned" holds for the cover image too.
briefsRouter.get(
  "/briefs/:id/cover-image",
  asyncHandler(async (_req, res) => {
    const brief = res.locals.brief as IntelligenceBrief;
    const data = brief.coverImageKey ? await storage.read(brief.coverImageKey) : null;
    if (!data) {
      res.status(404).json({ error: "Brief has no cover image" });
      return;
    }
    // The key's extension is server-generated from the sniffed bytes on upload,
    // so it's a trustworthy content type rather than anything the client said.
    res.type(extname(brief.coverImageKey!)).send(data);
  }),
);

briefsRouter.post(
  "/briefs/:id/cover-image",
  (req, res, next) => {
    uploadCoverImage.single("coverImage")(req, res, (err: unknown) => {
      if (err) {
        res.status(422).json({ error: err instanceof Error ? err.message : "Invalid coverImage upload" });
        return;
      }
      next();
    });
  },
  asyncHandler(async (req, res) => {
    const brief = res.locals.brief as IntelligenceBrief;
    const file = req.file;
    if (!file) {
      res.status(422).json({ error: "coverImage file is required" });
      return;
    }

    const imageType = sniffImageType(file.buffer);
    if (!imageType) {
      res.status(422).json({ error: INVALID_COVER_IMAGE_MESSAGE });
      return;
    }

    // Server-generated key (spec v3 §20.4 "no user-supplied path"): the
    // client's filename never reaches the filesystem.
    const key = `${brief.id}-${randomUUID()}.${imageType}`;
    await storage.save(key, file.buffer, `image/${imageType}`);
    try {
      await briefRepo().update({ id: brief.id }, { coverImageKey: key });
    } catch (err) {
      // The row still points at the old key, so the file just written is
      // unreachable: drop it rather than leaking it on every failed update.
      await deleteQuietly(key);
      throw err;
    }

    if (brief.coverImageKey) await deleteQuietly(brief.coverImageKey);

    await respondWithBrief(res, brief.id);
  }),
);

briefsRouter.delete(
  "/briefs/:id",
  asyncHandler(async (req, res) => {
    const brief = res.locals.brief as IntelligenceBrief;

    await briefRepo().delete({ id: brief.id });
    // The row is gone, so nothing can ever reference this key again; without
    // this the file outlives its Brief on disk (and stays fetchable) forever.
    if (brief.coverImageKey) await deleteQuietly(brief.coverImageKey);
    res.status(204).end();
  }),
);
