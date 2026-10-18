import "reflect-metadata";
import { describe, expect, it } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { AppDataSource } from "../src/data-source";
import { Article } from "../src/entities/Article";
import { Entity } from "../src/entities/Entity";
import { EvidenceSet } from "../src/entities/EvidenceSet";
import { GkgAnnotation } from "../src/entities/GkgAnnotation";
import { GenerationRun } from "../src/entities/GenerationRun";
import { Publisher } from "../src/entities/Publisher";
import { Story } from "../src/entities/Story";
import { leaningFor } from "../src/lib/publisherLeaning";
import { setupTestDb } from "./setupTestDb";

setupTestDb();

async function token(email: string) {
  const response = await request(createApp()).post("/api/v1/auth/register").send({ email, password: "correct-horse", role: "investor" });
  return response.body.token as string;
}

describe("investor watchlist", () => {
  it("creates, lists and removes owned Tickers", async () => {
    const investor = await token("watchlist-owner@example.com");
    const created = await request(createApp()).post("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`).send({ kind: "ticker", value: " aapl " });
    expect(created.status).toBe(201);
    expect(created.body.value).toBe("AAPL");

    const listed = await request(createApp()).get("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`);
    expect(listed.body.items).toHaveLength(1);
    expect(listed.body.items[0]).toMatchObject({ kind: "ticker", value: "AAPL" });

    const removed = await request(createApp()).delete(`/api/v1/watchlist/${created.body.id}`).set("Authorization", `Bearer ${investor}`);
    expect(removed.status).toBe(204);
    expect((await request(createApp()).get("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`)).body.items).toEqual([]);
  });

  it("accepts sectors, rejects duplicates and blocks other roles", async () => {
    const investor = await token("watchlist-sector@example.com");
    const first = await request(createApp()).post("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`).send({ kind: "sector", value: "Technology" });
    expect(first.status).toBe(201);
    expect((await request(createApp()).post("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`).send({ kind: "sector", value: "technology" })).status).toBe(409);
    expect((await request(createApp()).post("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`).send({ kind: "ticker", value: "bad ticker" })).status).toBe(422);

    const student = await request(createApp()).post("/api/v1/auth/register").send({ email: "watchlist-student@example.com", password: "correct-horse", role: "student" });
    expect((await request(createApp()).get("/api/v1/watchlist").set("Authorization", `Bearer ${student.body.token}`)).status).toBe(403);
  });

  // Chapter 06 item 3: a row carries information, not just a link. A Ticker row
  // states how many Stories resolve to it and when the newest last changed; a
  // sector row states how many of its Stories carry an analysis and the coverage
  // composition of its reporting.
  it("serves each watchlist row with the counts and freshness behind it", async () => {
    const investor = await token("watchlist-rich@example.com");
    const left = await AppDataSource.getRepository(Publisher).save({
      name: "Guardian", domain: "watchlist-guardian.example", ...leaningFor("theguardian.com"),
    });
    const unrated = await AppDataSource.getRepository(Publisher).save({ name: "Plain", domain: "watchlist-plain.example" });
    const story = await AppDataSource.getRepository(Story).save({
      slug: "watchlist-ticker-story",
      title: "Apple ships",
      summary: null,
      category: "business",
      firstSeenAt: new Date("2026-01-01T00:00:00Z"),
      lastSeenAt: new Date("2026-01-01T00:00:00Z"),
      lastUpdatedAt: new Date("2026-01-02T00:00:00Z"),
    });
    const article = await AppDataSource.getRepository(Article).save({
      storyId: story.id,
      storyAssignmentStatus: "auto_accepted" as const,
      publisherId: left.id,
      title: "Apple ships",
      url: "https://watchlist-guardian.example/apple",
      analysisText: "Apple shipped.",
      analysisTextMode: "manual_fixture",
      publishedAt: new Date("2026-01-01T00:00:00Z"),
    });
    const secondArticle = await AppDataSource.getRepository(Article).save({
      storyId: story.id,
      storyAssignmentStatus: "auto_accepted" as const,
      publisherId: unrated.id,
      title: "Also Apple",
      url: "https://watchlist-plain.example/apple",
      analysisText: "Apple again.",
      analysisTextMode: "manual_fixture",
      publishedAt: new Date("2026-01-01T00:00:00Z"),
    });
    for (const [index, status] of ["auto_accepted", "pending_review", null].entries()) {
      await AppDataSource.getRepository(Article).save({
        storyId: status ? story.id : null,
        storyAssignmentStatus: status as "auto_accepted" | "pending_review" | null,
        publisherId: left.id,
        title: `Additional Apple report ${index}`,
        url: `https://watchlist-guardian.example/extra-${index}`,
        analysisText: "Further reporting about Apple.", analysisTextMode: "manual_fixture",
        publishedAt: new Date("2026-01-02T00:00:00Z"),
      });
    }
    await AppDataSource.getRepository(Entity).save({
      kind: "organization",
      canonicalName: "Apple",
      normalizedName: "apple",
      featureId: null,
      ticker: "AAPL",
    });
    for (const row of [article, secondArticle]) {
      await AppDataSource.getRepository(GkgAnnotation).save({
        articleId: row.id,
        kind: "organization",
        surfaceName: "Apple",
        charOffset: 0,
        locationDetail: null,
      });
    }
    const evidenceSet = await AppDataSource.getRepository(EvidenceSet).save({
      storyId: story.id,
      contentHash: "watchlist-fixture-hash",
      articleCount: 2,
      distinctPublisherCount: 2,
      dataMode: "manual_fixture",
    });
    await AppDataSource.getRepository(GenerationRun).save({
      storyId: story.id,
      evidenceSetId: evidenceSet.id,
      lens: "investor_implication",
      promptVersion: "v1",
      provider: "mock",
      model: "mock",
      status: "completed",
      startedAt: new Date("2026-01-03T00:00:00Z"),
      completedAt: new Date("2026-01-03T00:00:05Z"),
    });
    await request(createApp()).post("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`).send({ kind: "ticker", value: "AAPL" });
    await request(createApp()).post("/api/v1/watchlist").set("Authorization", `Bearer ${investor}`).send({ kind: "sector", value: "business" });

    const res = await request(createApp()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${investor}`);

    expect(res.status).toBe(200);
    const tickerRow = res.body.watchlist.find((item: { kind: string }) => item.kind === "ticker");
    expect(tickerRow.stats).toEqual({ storyCount: 1, lastUpdatedAt: "2026-01-02T00:00:00.000Z" });
    expect(tickerRow.quote).toMatchObject({ ticker: "AAPL", source: "mock" });
    const sectorRow = res.body.watchlist.find((item: { kind: string }) => item.kind === "sector");
    expect(sectorRow.coverage).toMatchObject({
      storyCount: 1,
      articleCount: 3,
      analysedCount: 1,
      coverageSpectrum: { left: 2, centre: 0, right: 0, unrated: 1, total: 3, blindspot: "left" },
    });
  });
});
