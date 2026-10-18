import "reflect-metadata";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { signToken } from "../src/auth/jwt";
import { AppDataSource } from "../src/data-source";
import { Article } from "../src/entities/Article";
import { Entity } from "../src/entities/Entity";
import { EvidenceSet } from "../src/entities/EvidenceSet";
import { EvidenceSetArticle } from "../src/entities/EvidenceSetArticle";
import { GkgAnnotation } from "../src/entities/GkgAnnotation";
import { Publisher } from "../src/entities/Publisher";
import { Story } from "../src/entities/Story";
import { User } from "../src/entities/User";
import { setCacheClientForTests } from "../src/lib/cache";
import { MockSynthesisProvider } from "../src/synthesis/MockSynthesisProvider";
import { OpenAICompatibleSynthesisProvider } from "../src/synthesis/OpenAICompatibleSynthesisProvider";
import { fakeRedis, type FakeCache } from "./fakeCache";
import { setupTestDb } from "./setupTestDb";

setupTestDb();
let redis: FakeCache;

beforeEach(async () => {
  await AppDataSource.query(`TRUNCATE "articles", "publishers", "stories", "entities", "users", "evidence_sets" CASCADE`);
  redis = fakeRedis();
  setCacheClientForTests(redis);
});

afterEach(() => {
  setCacheClientForTests(undefined);
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

async function fixture() {
  const user = await AppDataSource.getRepository(User).save({ email: "investor@market.example", passwordHash: "unused", role: "investor" });
  const story = await AppDataSource.getRepository(Story).save({
    slug: "market-story", title: "Market story", summary: null, category: "technology",
    firstSeenAt: new Date("2026-01-01T00:00:00Z"), lastSeenAt: new Date("2026-01-06T00:00:00Z"),
  });
  const articles: Article[] = [];
  for (const [index, name] of ["Northwind Ledger", "Harbour Dispatch"].entries()) {
    const publisher = await AppDataSource.getRepository(Publisher).save({ name, domain: `market-${index}.example` });
    articles.push(await AppDataSource.getRepository(Article).save({
      storyId: story.id, storyAssignmentStatus: "auto_accepted", publisherId: publisher.id,
      title: index === 0 ? "Northwind licence change reported" : "Approval remains pending",
      url: `https://market-${index}.example/report`,
      analysisText: index === 0 ? "The company changed its licence terms." : "Officials said the approval remains pending.",
      analysisTextMode: "feed_excerpt", publishedAt: new Date(`2026-01-0${index + 4}T00:00:00Z`),
    }));
  }
  await AppDataSource.getRepository(Entity).save({ kind: "organization", canonicalName: "Northwind", normalizedName: "northwind", featureId: null, ticker: "NWD" });
  await AppDataSource.getRepository(GkgAnnotation).save({ articleId: articles[0].id, kind: "organization", surfaceName: "Northwind", charOffset: 0, locationDetail: null });
  return { story, articles, authorization: `Bearer ${signToken({ sub: user.id, role: "investor" })}` };
}

const post = (storyId: string, authorization: string) => request(createApp()).post(`/api/v1/stories/${storyId}/market-read`).set("Authorization", authorization);
const timeline = (storyId: string, authorization: string) => request(createApp()).get(`/api/v1/stories/${storyId}/timeline`).set("Authorization", authorization);

function readCacheKey() {
  return [...redis.values.keys()].find((key) => key.startsWith("tessera:market-read:v2:"))!;
}

describe("Market Read HTTP route", () => {
  it("regenerates cached answers that have no frozen evidence identity", async () => {
    const { story, authorization } = await fixture();
    const first = await post(story.id, authorization);
    const key = readCacheKey();
    redis.values.set(key, JSON.stringify({ ...first.body.marketRead, evidenceSetId: null }));

    const second = await post(story.id, authorization);

    expect(second.status).toBe(200);
    expect(second.body.marketRead.evidenceSetId).toEqual(expect.any(String));
    expect(second.body.marketRead.evidenceSetId).not.toBe(first.body.marketRead.evidenceSetId);
  });

  it("reuses the original frozen evidence and citations without writing another set on a cache hit", async () => {
    const { story, articles, authorization } = await fixture();
    const original = MockSynthesisProvider.prototype.complete;
    const complete = vi.spyOn(MockSynthesisProvider.prototype, "complete").mockImplementation(async function (this: MockSynthesisProvider, input) {
      expect(await AppDataSource.getRepository(EvidenceSet).count()).toBe(1);
      expect(await AppDataSource.getRepository(EvidenceSetArticle).count()).toBe(2);
      return original.call(this, input);
    });

    const first = await post(story.id, authorization);
    const frozenTimeline = await timeline(story.id, authorization);
    const second = await post(story.id, authorization);
    const reusedTimeline = await timeline(story.id, authorization);

    expect(first.status).toBe(200);
    expect(second.status).toBe(200);
    expect(second.body).toEqual(first.body);
    expect(first.body.marketRead.evidenceSetId).toEqual(expect.any(String));
    expect(first.body.marketRead.citationDetails.map((row: { articleId: string }) => row.articleId)).toEqual(articles.map((article) => article.id));
    expect(complete).toHaveBeenCalledTimes(1);
    expect(frozenTimeline.body.events).toContainEqual(expect.objectContaining({ kind: "evidence_frozen", id: first.body.marketRead.evidenceSetId, articleCount: 2 }));
    expect(reusedTimeline.body.events).toEqual(frozenTimeline.body.events);
    // These counts explicitly check the persistence side effect that reuse must avoid.
    expect(await AppDataSource.getRepository(EvidenceSet).count()).toBe(1);
    expect(await AppDataSource.getRepository(EvidenceSetArticle).count()).toBe(2);
    const frozen = await AppDataSource.getRepository(EvidenceSetArticle).find({ where: { evidenceSetId: first.body.marketRead.evidenceSetId }, order: { sourceRank: "ASC" } });
    expect(frozen.map((row) => row.evidenceId)).toEqual(first.body.marketRead.citations);
    expect(frozen.map((row) => row.articleId)).toEqual(articles.map((article) => article.id));
  });

  it("treats malformed cached citations as a miss", async () => {
    const { story, authorization } = await fixture();
    const first = await post(story.id, authorization);
    redis.values.set(readCacheKey(), JSON.stringify({ ...first.body.marketRead, citations: ["A99"] }));
    const second = await post(story.id, authorization);
    expect(second.status).toBe(200);
    expect(second.body.marketRead.citations).toEqual(["A1", "A2"]);
    expect(second.body.marketRead.evidenceSetId).not.toBe(first.body.marketRead.evidenceSetId);
    redis.values.set(readCacheKey(), JSON.stringify({ ...second.body.marketRead, citationDetails: [{ evidenceId: "A1" }] }));
    const third = await post(story.id, authorization);
    expect(third.status).toBe(200);
    expect(third.body.marketRead.citationDetails).toHaveLength(2);
    expect(third.body.marketRead.evidenceSetId).not.toBe(second.body.marketRead.evidenceSetId);
  });

  it("reuses small price changes and regenerates on bucket, reporting or synthesis identity changes", async () => {
    const { story, articles, authorization } = await fixture();
    const prompts: string[] = [];
    vi.spyOn(MockSynthesisProvider.prototype, "complete").mockImplementation(async (input) => {
      prompts.push(input.prompt);
      return JSON.stringify({ read: "Reporting describes a licence change while the indicators show the market data.", citations: ["A1", "A2"] });
    });
    redis.values.set("tessera:quote:v1:NWD", JSON.stringify({ quote: { ticker: "NWD", price: 104.4, change: 1.2, changePercent: 1.16, source: "mock" } }));
    const first = await post(story.id, authorization);
    redis.values.set("tessera:quote:v1:NWD", JSON.stringify({ quote: { ticker: "NWD", price: 104.51, change: 1.31, changePercent: 1.17, source: "mock" } }));
    const nudged = await post(story.id, authorization);
    expect(nudged.body).toEqual(first.body);
    redis.values.set("tessera:quote:v1:NWD", JSON.stringify({ quote: { ticker: "NWD", price: 106.1, change: 2.9, changePercent: 1.6, source: "mock" } }));
    const crossed = await post(story.id, authorization);
    expect(crossed.status).toBe(200);
    expect(crossed.body.marketRead.evidenceSetId).not.toBe(first.body.marketRead.evidenceSetId);
    expect(prompts).toHaveLength(2);
    expect(prompts[0]).toContain("price 104.40");
    expect(prompts[1]).toContain("price 106.10");

    await AppDataSource.getRepository(Article).update(articles[0].id, { analysisText: "A".repeat(950) + "first ending" });
    const enriched = await post(story.id, authorization);
    await AppDataSource.getRepository(Article).update(articles[0].id, { analysisText: "A".repeat(950) + "second ending" });
    const changed = await post(story.id, authorization);
    expect(changed.status).toBe(200);
    expect(changed.body.marketRead.evidenceSetId).not.toBe(enriched.body.marketRead.evidenceSetId);

    vi.spyOn(OpenAICompatibleSynthesisProvider.prototype, "complete").mockResolvedValue(JSON.stringify({ read: "Reporting describes a licence change alongside market indicators.", citations: ["A1"] }));
    vi.stubEnv("SYNTHESIS_PROVIDER", "openai");
    vi.stubEnv("SYNTHESIS_API_KEY", "test-only");
    vi.stubEnv("SYNTHESIS_API_BASE", "https://synthesis.example/v1");
    vi.stubEnv("SYNTHESIS_ALLOWED_ORIGIN", "https://synthesis.example");
    vi.stubEnv("SYNTHESIS_MODEL", "model-one");
    const otherProvider = await post(story.id, authorization);
    expect(otherProvider.status).toBe(200);
    expect(otherProvider.body.marketRead).toMatchObject({ provider: "https://synthesis.example", model: "model-one" });
    expect(otherProvider.body.marketRead.contentHash).not.toBe(changed.body.marketRead.contentHash);
    vi.stubEnv("SYNTHESIS_MODEL", "model-two");
    const otherModel = await post(story.id, authorization);
    expect(otherModel.status).toBe(200);
    expect(otherModel.body.marketRead.contentHash).not.toBe(otherProvider.body.marketRead.contentHash);
  });

  it("keeps refusals uncached and allows a later identical request to try again", async () => {
    const { story, authorization } = await fixture();
    const complete = vi.spyOn(MockSynthesisProvider.prototype, "complete").mockResolvedValue("I cannot answer that.");
    for (let i = 0; i < 2; i++) {
      const refused = await post(story.id, authorization);
      expect(refused.status).toBe(422);
      expect(refused.body.errorCode).toBe("unparseable_output");
      expect(readCacheKey()).toBeUndefined();
    }
    expect(complete).toHaveBeenCalledTimes(2);
  });

  it("allows cache outages and provider recovery, while snapshot failure prevents synthesis", async () => {
    const { story, authorization } = await fixture();
    vi.spyOn(redis, "get").mockRejectedValue(new Error("cache unavailable"));
    vi.spyOn(redis, "set").mockRejectedValue(new Error("cache unavailable"));
    const complete = vi.spyOn(MockSynthesisProvider.prototype, "complete");
    complete.mockRejectedValueOnce(new Error("synthesis unavailable"));
    expect((await post(story.id, authorization)).status).toBe(500);
    expect((await post(story.id, authorization)).status).toBe(200);

    await AppDataSource.query('ALTER TABLE "evidence_sets" ADD CONSTRAINT "reject_test_snapshot" CHECK (false) NOT VALID');
    try {
      expect((await post(story.id, authorization)).status).toBe(500);
      expect(complete).toHaveBeenCalledTimes(2);
    } finally {
      await AppDataSource.query('ALTER TABLE "evidence_sets" DROP CONSTRAINT "reject_test_snapshot"');
    }
  });

  it("selects eight accepted Articles chronologically with stable ids for tied dates", async () => {
    const { story, articles, authorization } = await fixture();
    const tiedAt = new Date("2026-01-04T00:00:00Z");
    await AppDataSource.getRepository(Article).update(articles[1].id, { publishedAt: tiedAt });
    for (let i = 0; i < 8; i++) {
      articles.push(await AppDataSource.getRepository(Article).save({
        storyId: story.id, storyAssignmentStatus: "auto_accepted", publisherId: articles[0].publisherId,
        title: `Extra report ${i}`, url: `https://market-0.example/extra-${i}`,
        analysisText: `Extra reporting ${i}`, analysisTextMode: "feed_excerpt", publishedAt: tiedAt,
      }));
    }
    await AppDataSource.getRepository(Article).save({
      storyId: story.id, storyAssignmentStatus: "pending_review", publisherId: articles[0].publisherId,
      title: "Pending report must not be cited", url: "https://market-0.example/pending",
      analysisText: "Pending report", analysisTextMode: "feed_excerpt", publishedAt: new Date("2020-01-01"),
    });
    const result = await post(story.id, authorization);
    expect(result.status).toBe(200);
    const frozen = await AppDataSource.getRepository(EvidenceSetArticle).find({ where: { evidenceSetId: result.body.marketRead.evidenceSetId }, order: { sourceRank: "ASC" } });
    expect(frozen.map((row) => row.articleId)).toEqual(articles.map((article) => article.id).sort().slice(0, 8));
    expect(frozen.map((row) => row.evidenceId)).toEqual(["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8"]);
  });

  it("retains missing Story, missing market data and Investor-only HTTP responses", async () => {
    const { story, authorization } = await fixture();
    expect((await post("not-a-uuid", authorization)).status).toBe(404);
    expect((await post("00000000-0000-0000-0000-000000000000", authorization)).status).toBe(404);
    expect((await request(createApp()).post(`/api/v1/stories/${story.id}/market-read`)).status).toBe(401);
    const student = await AppDataSource.getRepository(User).save({ email: "student@market.example", passwordHash: "unused", role: "student" });
    expect((await post(story.id, `Bearer ${signToken({ sub: student.id, role: "student" })}`)).status).toBe(403);
    await AppDataSource.getRepository(Entity).delete({ ticker: "NWD" });
    const noMarket = await post(story.id, authorization);
    expect(noMarket.status).toBe(422);
    expect(noMarket.body.error).toBe("This Story has no usable market data to read");
    expect(await AppDataSource.getRepository(EvidenceSet).count()).toBe(0);
  });
});
