import "reflect-metadata";
import { readdir, rm } from "node:fs/promises";
import bcrypt from "bcryptjs";
import { afterAll, describe, expect, it, beforeAll } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { AppDataSource } from "../src/data-source";
import { Publisher } from "../src/entities/Publisher";
import { Story } from "../src/entities/Story";
import { Article } from "../src/entities/Article";
import { User } from "../src/entities/User";
import { EMBEDDING_DIMENSIONS } from "../src/embeddings/EmbeddingProvider";
import { toVectorLiteral } from "../src/embeddings/pgvector";
import { signToken } from "../src/auth/jwt";
import { setupTestDb } from "./setupTestDb";

setupTestDb();

// vitest.config.ts points UPLOADS_DIR at a temp dir; this is the disk half of
// setupTestDb's teardown, so an upload test leaves nothing behind either.
afterAll(async () => {
  await rm(process.env.UPLOADS_DIR!, { recursive: true, force: true });
});

const app = () => createApp();

const unknownBriefId = "00000000-0000-0000-0000-000000000000";
const unknownStoryId = "00000000-0000-0000-0000-000000000001";

async function registerAndLogin(email: string, role: "student" | "investor" = "student"): Promise<string> {
  const res = await request(app()).post("/api/v1/auth/register").send({ email, password: "correct-horse", role });
  return res.body.token as string;
}

let storyId: string;

beforeAll(async () => {
  const publisher = await AppDataSource.getRepository(Publisher).save({
    name: "Briefs Publisher",
    domain: "briefs-publisher.example",
  });
  const story = await AppDataSource.getRepository(Story).save({
    slug: "briefs-story",
    title: "Briefs Story",
    summary: null,
    category: "technology",
    firstSeenAt: new Date("2026-01-01T00:00:00Z"),
    lastSeenAt: new Date("2026-01-01T00:00:00Z"),
  });
  storyId = story.id;
  const articles = AppDataSource.getRepository(Article);
  await articles.save({
    storyId: story.id,
    storyAssignmentStatus: "auto_accepted" as const,
    publisherId: publisher.id,
    title: "Briefs Article One",
    url: "https://briefs-publisher.example/one",
    analysisText: "One.",
    analysisTextMode: "manual_fixture",
    publishedAt: new Date("2026-01-01T00:00:00Z"),
  });
  await articles.save({
    storyId: story.id,
    storyAssignmentStatus: "auto_accepted" as const,
    publisherId: publisher.id,
    title: "Briefs Article Two",
    url: "https://briefs-publisher.example/two",
    analysisText: "Two.",
    analysisTextMode: "manual_fixture",
    publishedAt: new Date("2026-01-01T01:00:00Z"),
  });
});

// A story the analysis endpoint will accept (ADR-0027's two-publisher minimum),
// with the embeddings evidence selection ranks by. The provider is the Mock one
// (vitest.config pins SYNTHESIS_API_KEY empty), so a completed run is fixture
// data, not a network call.
function distinctVector(seed: number): number[] {
  const vector = new Array<number>(EMBEDDING_DIMENSIONS).fill(0);
  vector[0] = 1;
  vector[EMBEDDING_DIMENSIONS - 1 - (seed % 512)] = 0.35;
  return vector;
}

async function analysableStory(): Promise<string> {
  const story = await AppDataSource.getRepository(Story).save({
    slug: `briefs-analysis-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    title: "Semiconductor alliance moves to fabrication",
    summary: null,
    category: "technology",
    firstSeenAt: new Date("2026-01-01T00:00:00Z"),
    lastSeenAt: new Date("2026-01-09T00:00:00Z"),
  });
  for (const [index, title] of ["Pilot line targets 2027 output", "Subsidy timing still unresolved"].entries()) {
    const publisher = await AppDataSource.getRepository(Publisher).save({
      domain: `briefs-outlet-${story.id.slice(0, 8)}-${index}.example`,
      name: `Briefs Outlet ${index}`,
    });
    const article = await AppDataSource.getRepository(Article).save({
      storyId: story.id,
      storyAssignmentStatus: "auto_accepted",
      storyAssignmentScore: 0.95,
      publisherId: publisher.id,
      title,
      url: `https://briefs-outlet-${story.id.slice(0, 8)}-${index}.example/report`,
      analysisText: `${title} body text`,
      analysisTextMode: "manual_fixture",
      publishedAt: new Date(`2026-01-0${2 + index}T00:00:00Z`),
    });
    await AppDataSource.query(`UPDATE "articles" SET "embedding" = $1::vector WHERE "id" = $2`, [
      toVectorLiteral(distinctVector(index)),
      article.id,
    ]);
  }
  return story.id;
}

async function completedRun(token: string): Promise<{ storyId: string; runId: string; evidenceCount: number }> {
  const id = await analysableStory();
  const res = await request(app()).post(`/api/v1/stories/${id}/analysis`).set("Authorization", `Bearer ${token}`).send({});
  expect(res.status).toBe(200);
  expect(res.body.status).toBe("completed");
  const rows = await AppDataSource.query(
    `SELECT COUNT(*)::int AS n FROM "evidence_set_articles" esa
      JOIN "generation_runs" gr ON gr."evidenceSetId" = esa."evidenceSetId"
      WHERE gr."id" = $1`,
    [res.body.id],
  );
  return { storyId: id, runId: res.body.id, evidenceCount: Number(rows[0].n) };
}

describe("POST /api/v1/briefs", () => {
  it("rejects an unauthenticated request with 401", async () => {
    const res = await request(app())
      .post("/api/v1/briefs")
      .send({ title: "x", category: "technology", storyId });
    expect(res.status).toBe(401);
  });

  // The Brief router's Student/Investor guard is router-level, and an *unpathed*
  // router-level guard runs for every request Express routes into that router —
  // including paths it does not serve — so it silently 403'd Admins on every
  // endpoint mounted after it in app.ts (search, then ingestion). Scoping it to
  // /briefs is the fix; this pins both halves of it.
  it("refuses an Admin a Brief without guarding endpoints mounted after this router", async () => {
    const passwordHash = await bcrypt.hash("correct-horse", 10);
    const admin = await AppDataSource.getRepository(User).save({
      email: "brief-admin-scope@example.com",
      passwordHash,
      role: "admin",
    });
    const token = signToken({ sub: admin.id, role: admin.role });

    const brief = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "Admins own no Briefs", category: "technology", storyId });
    expect(brief.status).toBe(403);

    const search = await request(app()).get("/api/v1/search?q=briefs").set("Authorization", `Bearer ${token}`);
    expect(search.status).toBe(200);
  });

  it("creates a Brief on a Story, owned by the caller, defaulting note and capacity", async () => {
    const token = await registerAndLogin("brief-create@example.com");
    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "My Brief", category: "technology", storyId });

    expect(res.status).toBe(201);
    expect(res.body).toMatchObject({
      title: "My Brief",
      note: null,
      category: "technology",
      articleCapacityLimit: 20,
      articleCount: 0,
      story: { id: storyId, title: "Briefs Story", slug: "briefs-story" },
    });
  });

  it("rejects a Brief with no Story with 422, and one pointing at no Story there is", async () => {
    const token = await registerAndLogin("brief-no-story@example.com");
    const missing = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "x", category: "technology" });
    expect(missing.status).toBe(422);
    expect(missing.body.error).toMatch(/storyId is required/);

    const notAUuid = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "x", category: "technology", storyId: "not-a-uuid" });
    expect(notAUuid.status).toBe(422);

    const unknown = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "x", category: "technology", storyId: unknownStoryId });
    expect(unknown.status).toBe(422);
    expect(unknown.body.error).toMatch(/existing Story/);
  });

  it("rejects a missing title with 422", async () => {
    const token = await registerAndLogin("brief-no-title@example.com");
    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ category: "technology", storyId });
    expect(res.status).toBe(422);
  });

  it("rejects an unknown category with 422", async () => {
    const token = await registerAndLogin("brief-bad-category@example.com");
    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "x", category: "not-a-real-category", storyId });
    expect(res.status).toBe(422);
  });

  it("rejects a non-positive articleCapacityLimit with 422", async () => {
    const token = await registerAndLogin("brief-bad-capacity@example.com");
    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "x", category: "technology", storyId, articleCapacityLimit: 0 });
    expect(res.status).toBe(422);
  });

  it("rejects a non-number articleCapacityLimit with 422", async () => {
    const token = await registerAndLogin("brief-non-number-capacity@example.com");
    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "x", category: "technology", storyId, articleCapacityLimit: true });
    expect(res.status).toBe(422);
  });
});

// Chapter 04 item 5: saving an analysis is still one endpoint with create, and the
// Story now comes from the run rather than riding beside it.
describe("saving an analysis into a Brief", () => {
  it("creates a Brief whose Story is the run's own, counting the frozen evidence rows", async () => {
    const token = await registerAndLogin("brief-save-analysis@example.com");
    const analysis = await completedRun(token);

    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ generationRunId: analysis.runId });

    expect(res.status).toBe(201);
    // Saving pre-fills what a hand-made Brief states: the Story's own title and
    // category, and the mandated capacity default.
    expect(res.body).toMatchObject({
      title: "Semiconductor alliance moves to fabrication",
      category: "technology",
      story: { id: analysis.storyId },
      generationRunId: analysis.runId,
      articleCount: analysis.evidenceCount,
    });

    const detail = await request(app()).get(`/api/v1/briefs/${res.body.id}`).set("Authorization", `Bearer ${token}`);
    expect(detail.status).toBe(200);
    // The record serves the full public Story — the same shape /stories/:id
    // does, coverage spectrum included — and the frozen analysis beside it.
    expect(detail.body.story).toMatchObject({ id: analysis.storyId, articleCount: 2, coverageSpectrum: {} });
    expect(detail.body.analysis).not.toBeNull();
  });

  it("refuses a storyId that disagrees with the analysis it saves", async () => {
    const token = await registerAndLogin("brief-mismatched-story@example.com");
    const analysis = await completedRun(token);

    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ generationRunId: analysis.runId, storyId });
    expect(res.status).toBe(422);
    expect(res.body.error).toMatch(/must match the Story/);
  });

  it("refuses a capacity below the evidence rows the analysis carries", async () => {
    const token = await registerAndLogin("brief-capacity-vs-analysis@example.com");
    const analysis = await completedRun(token);

    const res = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ generationRunId: analysis.runId, articleCapacityLimit: 1 });
    expect(res.status).toBe(422);
    expect(res.body.error).toMatch(/evidence row/);
  });
});

describe("Brief ownership and lifecycle", () => {
  it("blocks reading, updating, and deleting a Brief owned by someone else with 403; 404 for an unknown Brief", async () => {
    const ownerToken = await registerAndLogin("brief-owner@example.com");
    const otherToken = await registerAndLogin("brief-other@example.com", "investor");

    const created = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${ownerToken}`)
      .send({ title: "Owned Brief", category: "business", storyId });
    const briefId = created.body.id;

    const readByOther = await request(app())
      .get(`/api/v1/briefs/${briefId}`)
      .set("Authorization", `Bearer ${otherToken}`);
    expect(readByOther.status).toBe(403);

    const updateByOther = await request(app())
      .patch(`/api/v1/briefs/${briefId}`)
      .set("Authorization", `Bearer ${otherToken}`)
      .send({ title: "Hijacked" });
    expect(updateByOther.status).toBe(403);

    const deleteByOther = await request(app())
      .delete(`/api/v1/briefs/${briefId}`)
      .set("Authorization", `Bearer ${otherToken}`);
    expect(deleteByOther.status).toBe(403);

    const readUnknown = await request(app())
      .get(`/api/v1/briefs/${unknownBriefId}`)
      .set("Authorization", `Bearer ${ownerToken}`);
    expect(readUnknown.status).toBe(404);

    const readMalformed = await request(app())
      .get("/api/v1/briefs/not-a-uuid")
      .set("Authorization", `Bearer ${ownerToken}`);
    expect(readMalformed.status).toBe(404);
  });

  it("lets the owner read, update, and delete their own Brief", async () => {
    const token = await registerAndLogin("brief-crud@example.com");
    const created = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "CRUD Brief", note: "initial note", category: "science", storyId });
    const briefId = created.body.id;

    const read = await request(app()).get(`/api/v1/briefs/${briefId}`).set("Authorization", `Bearer ${token}`);
    expect(read.status).toBe(200);
    expect(read.body).toMatchObject({ title: "CRUD Brief", note: "initial note", story: { id: storyId } });
    // #55 added the frozen generation a Brief may hold. A Brief made by hand
    // holds none, and says so rather than omitting the field.
    expect(read.body).toMatchObject({ generationRunId: null, analysis: null, articleCount: 0 });

    const updated = await request(app())
      .patch(`/api/v1/briefs/${briefId}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "CRUD Brief Renamed", note: null });
    expect(updated.status).toBe(200);
    expect(updated.body).toMatchObject({ title: "CRUD Brief Renamed", note: null });

    const deleted = await request(app()).delete(`/api/v1/briefs/${briefId}`).set("Authorization", `Bearer ${token}`);
    expect(deleted.status).toBe(204);

    const readAfterDelete = await request(app())
      .get(`/api/v1/briefs/${briefId}`)
      .set("Authorization", `Bearer ${token}`);
    expect(readAfterDelete.status).toBe(404);
  });

  it("refuses to move a Brief to another Story, or to freeze another Story's analysis", async () => {
    const token = await registerAndLogin("brief-fixed-story@example.com");
    const created = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "Fixed Story Brief", category: "technology", storyId });

    const moveStory = await request(app())
      .patch(`/api/v1/briefs/${created.body.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ storyId: unknownStoryId });
    expect(moveStory.status).toBe(422);
    expect(moveStory.body.error).toMatch(/fixed when it is made/);

    // A completed run of a *different* Story: legal to generate, illegal to
    // freeze into this Brief.
    const analysis = await completedRun(token);
    const otherRun = await request(app())
      .patch(`/api/v1/briefs/${created.body.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ generationRunId: analysis.runId });
    expect(otherRun.status).toBe(422);
    expect(otherRun.body.error).toMatch(/its own Story/);
  });

  it("treats an empty-body PATCH as a no-op rather than a 500", async () => {
    const token = await registerAndLogin("brief-empty-patch@example.com");
    const created = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "Untouched Brief", category: "world", storyId });

    const res = await request(app())
      .patch(`/api/v1/briefs/${created.body.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({});
    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ title: "Untouched Brief", category: "world" });
  });

  it("only lists the caller's own Briefs, each carrying its Story", async () => {
    const tokenA = await registerAndLogin("brief-list-a@example.com");
    const tokenB = await registerAndLogin("brief-list-b@example.com", "investor");

    await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${tokenA}`)
      .send({ title: "A's Brief", category: "world", storyId });
    await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${tokenB}`)
      .send({ title: "B's Brief", category: "world", storyId });

    const listA = await request(app()).get("/api/v1/briefs").set("Authorization", `Bearer ${tokenA}`);
    expect(listA.status).toBe(200);
    expect(listA.body.items.map((b: { title: string }) => b.title)).toEqual(["A's Brief"]);
    expect(listA.body.items[0].story).toMatchObject({ id: storyId, title: "Briefs Story" });
  });
});

// 68-byte 1x1 transparent PNG: real magic bytes, small enough to hardcode.
const TINY_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
);

describe("POST /api/v1/briefs/:id/cover-image", () => {
  async function createBrief(token: string, title: string): Promise<string> {
    const created = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title, category: "technology", storyId });
    return created.body.id;
  }

  it("rejects an unauthenticated request with 401", async () => {
    const res = await request(app())
      .post(`/api/v1/briefs/${unknownBriefId}/cover-image`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });
    expect(res.status).toBe(401);
  });

  it("blocks uploading a cover image to a Brief owned by someone else with 403", async () => {
    const ownerToken = await registerAndLogin("brief-cover-owner@example.com");
    const otherToken = await registerAndLogin("brief-cover-other@example.com", "investor");
    const briefId = await createBrief(ownerToken, "Cover Owner Brief");

    const res = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${otherToken}`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });
    expect(res.status).toBe(403);
  });

  it("stores a valid PNG and serves it back through coverImageUrl", async () => {
    const token = await registerAndLogin("brief-cover-success@example.com");
    const briefId = await createBrief(token, "Cover Success Brief");

    const res = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });
    expect(res.status).toBe(200);
    expect(res.body.coverImageKey).toMatch(/\.png$/);
    expect(res.body.coverImageUrl).toBe(`/api/v1/briefs/${briefId}/cover-image`);

    const served = await request(app()).get(res.body.coverImageUrl).set("Authorization", `Bearer ${token}`);
    expect(served.status).toBe(200);
    expect(served.headers["content-type"]).toContain("image/png");
    expect(served.body).toEqual(TINY_PNG);
  });

  it("does not serve a cover image to an anonymous caller or a non-owner", async () => {
    const ownerToken = await registerAndLogin("brief-cover-read-owner@example.com");
    const otherToken = await registerAndLogin("brief-cover-read-other@example.com", "investor");
    const briefId = await createBrief(ownerToken, "Cover Read Brief");
    await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${ownerToken}`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });

    const coverImageUrl = `/api/v1/briefs/${briefId}/cover-image`;
    expect((await request(app()).get(coverImageUrl)).status).toBe(401);
    expect((await request(app()).get(coverImageUrl).set("Authorization", `Bearer ${otherToken}`)).status).toBe(403);
  });

  it("404s a Brief that has no cover image", async () => {
    const token = await registerAndLogin("brief-cover-absent@example.com");
    const briefId = await createBrief(token, "Cover Absent Brief");

    const res = await request(app())
      .get(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`);
    expect(res.status).toBe(404);
  });

  it("deletes the previous file when a cover image is replaced", async () => {
    const token = await registerAndLogin("brief-cover-replace@example.com");
    const briefId = await createBrief(token, "Cover Replace Brief");

    const first = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });

    const second = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });
    expect(second.body.coverImageKey).not.toBe(first.body.coverImageKey);

    // The URL is stable across a replace now, so the old file's absence is only
    // visible on disk: keys are `${briefId}-${uuid}.${ext}`, so exactly one
    // should survive.
    const files = await readdir(process.env.UPLOADS_DIR!);
    expect(files.filter((name) => name.startsWith(briefId))).toEqual([second.body.coverImageKey]);

    const newFile = await request(app())
      .get(second.body.coverImageUrl)
      .set("Authorization", `Bearer ${token}`);
    expect(newFile.status).toBe(200);
  });

  it("rejects a file over the 2 MB limit with 422", async () => {
    const token = await registerAndLogin("brief-cover-oversized@example.com");
    const briefId = await createBrief(token, "Cover Oversized Brief");

    const oversized = Buffer.concat([TINY_PNG, Buffer.alloc(2 * 1024 * 1024)]);
    const res = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", oversized, { filename: "cover.png", contentType: "image/png" });
    expect(res.status).toBe(422);
  });

  it("rejects a disallowed content type with 422", async () => {
    const token = await registerAndLogin("brief-cover-bad-type@example.com");
    const briefId = await createBrief(token, "Cover Bad Type Brief");

    const res = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", Buffer.from("not an image"), { filename: "cover.txt", contentType: "text/plain" });
    expect(res.status).toBe(422);
  });

  it("rejects bytes that are not really an image even with an image/png Content-Type", async () => {
    const token = await registerAndLogin("brief-cover-fake-png@example.com");
    const briefId = await createBrief(token, "Cover Fake PNG Brief");

    const res = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", Buffer.from("not actually a png"), { filename: "cover.png", contentType: "image/png" });
    expect(res.status).toBe(422);
  });

  it("deletes the stored cover image when its Brief is deleted", async () => {
    const token = await registerAndLogin("brief-cover-delete@example.com");
    const briefId = await createBrief(token, "Cover Delete Brief");

    const uploaded = await request(app())
      .post(`/api/v1/briefs/${briefId}/cover-image`)
      .set("Authorization", `Bearer ${token}`)
      .attach("coverImage", TINY_PNG, { filename: "cover.png", contentType: "image/png" });
    expect(uploaded.status).toBe(200);
    const key = uploaded.body.coverImageKey as string;
    expect(await readdir(process.env.UPLOADS_DIR!)).toContain(key);

    const deleted = await request(app()).delete(`/api/v1/briefs/${briefId}`).set("Authorization", `Bearer ${token}`);
    expect(deleted.status).toBe(204);

    // The row is gone; the file must not outlive it on disk.
    expect(await readdir(process.env.UPLOADS_DIR!)).not.toContain(key);
  });
});
