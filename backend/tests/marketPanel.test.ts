import "reflect-metadata";
import { beforeEach, describe, expect, it } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { signToken } from "../src/auth/jwt";
import { AppDataSource } from "../src/data-source";
import { Article } from "../src/entities/Article";
import { Entity } from "../src/entities/Entity";
import { GkgAnnotation } from "../src/entities/GkgAnnotation";
import { Publisher } from "../src/entities/Publisher";
import { Story } from "../src/entities/Story";
import { User } from "../src/entities/User";
import { setupTestDb } from "./setupTestDb";

setupTestDb();

const app = () => createApp();

async function token(role: "student" | "investor"): Promise<string> {
  const user = await AppDataSource.getRepository(User).save({
    email: `${role}@market.example`,
    passwordHash: "unused",
    role,
  });
  return signToken({ sub: user.id, role });
}

beforeEach(async () => {
  await AppDataSource.query(`TRUNCATE "gkg_annotations", "articles", "publishers", "stories", "entities", "users" CASCADE`);
});

async function createStory(ticker: string | null): Promise<string> {
  const publisher = await AppDataSource.getRepository(Publisher).save({ name: "Market Wire", domain: "market.example" });
  const story = await AppDataSource.getRepository(Story).save({
    slug: "market-story",
    title: "Market story",
    summary: null,
    category: "technology",
    firstSeenAt: new Date("2026-01-01T00:00:00Z"),
    lastSeenAt: new Date("2026-01-01T00:00:00Z"),
  });
  const article = await AppDataSource.getRepository(Article).save({
    storyId: story.id,
    storyAssignmentStatus: "auto_accepted" as const,
    publisherId: publisher.id,
    title: "Market report",
    url: "https://market.example/report",
    analysisText: null,
    analysisTextMode: "metadata_only",
    publishedAt: new Date("2026-01-01T00:00:00Z"),
  });
  const entity = await AppDataSource.getRepository(Entity).save({
    kind: "organization",
    canonicalName: "NVIDIA Corporation",
    normalizedName: "nvidia corporation",
    featureId: null,
    ticker,
  });
  await AppDataSource.getRepository(GkgAnnotation).save({
    articleId: article.id,
    kind: "organization",
    surfaceName: "NVIDIA Corporation",
    charOffset: 0,
    locationDetail: null,
  });
  expect(entity.ticker).toBe(ticker);
  return story.id;
}

async function seedOrganization(storyId: string, articleId: string, ticker: string, canonicalName: string): Promise<void> {
  await AppDataSource.getRepository(Entity).save({
    kind: "organization",
    canonicalName,
    normalizedName: canonicalName.toLowerCase(),
    featureId: null,
    ticker,
  });
}

// One annotation row is one occurrence (GkgAnnotation), so a name repeated here
// is repeated in the corpus's own terms.
async function annotate(articleId: string, surfaceName: string, times: number): Promise<void> {
  for (let n = 0; n < times; n += 1) {
    await AppDataSource.getRepository(GkgAnnotation).save({
      articleId,
      kind: "organization",
      surfaceName,
      charOffset: n,
      locationDetail: null,
    });
  }
}

describe("Story market panel", () => {
  it("serves a quoted series and indicators to Investors", async () => {
    const storyId = await createStory("NVDA");
    const response = await request(app()).get(`/api/v1/stories/${storyId}`).set("Authorization", `Bearer ${await token("investor")}`);

    expect(response.status).toBe(200);
    expect(response.body.marketStatus).toBe("ready");
    expect(response.body.marketTotal).toBe(1);
    expect(response.body.market).toHaveLength(1);
    expect(response.body.market[0]).toEqual(
      expect.objectContaining({
        entity: expect.objectContaining({ canonicalName: "NVIDIA Corporation", ticker: "NVDA" }),
        quote: expect.objectContaining({ ticker: "NVDA", source: "mock" }),
        indicators: expect.objectContaining({ sma50: expect.any(Number), rsi14: expect.any(Number), volatility: expect.any(Number) }),
      }),
    );
    expect(response.body.market[0].series.length).toBeGreaterThanOrEqual(252);
  });

  it("does not expose the Investor panel to another role", async () => {
    const storyId = await createStory("NVDA");
    const response = await request(app()).get(`/api/v1/stories/${storyId}`).set("Authorization", `Bearer ${await token("student")}`);

    expect(response.status).toBe(200);
    expect(response.body.market).toBeUndefined();
    expect(response.body.marketStatus).toBeUndefined();
  });

  it("returns an honest empty market when no organization carries a Ticker", async () => {
    const storyId = await createStory(null);
    const response = await request(app()).get(`/api/v1/stories/${storyId}`).set("Authorization", `Bearer ${await token("investor")}`);

    expect(response.status).toBe(200);
    expect(response.body.market).toBeNull();
    expect(response.body.marketStatus).toBe("empty");
    expect(response.body.marketTotal).toBe(0);
  });

  // Chapter 06 item 1: the ticker a Story shows is the one its reporting is
  // about. A title match outranks mentions, so a story headlined about Apple
  // shows AAPL even when Google is named more often in the bodies.
  it("ranks an organization named in a member title above one merely mentioned more often", async () => {
    const publisher = await AppDataSource.getRepository(Publisher).save({ name: "Market Wire", domain: "market.example" });
    const story = await AppDataSource.getRepository(Story).save({
      slug: "apple-story",
      title: "Apple story",
      summary: null,
      category: "technology",
      firstSeenAt: new Date("2026-01-01T00:00:00Z"),
      lastSeenAt: new Date("2026-01-01T00:00:00Z"),
    });
    const article = await AppDataSource.getRepository(Article).save({
      storyId: story.id,
      storyAssignmentStatus: "auto_accepted" as const,
      publisherId: publisher.id,
      title: "Apple unveils its next in-house chip",
      url: "https://market.example/apple-chip",
      analysisText: "The move pressures Google, analysts said, though Google has its own silicon programme.",
      analysisTextMode: "metadata_only",
      publishedAt: new Date("2026-01-01T00:00:00Z"),
    });
    await seedOrganization(story.id, article.id, "AAPL", "Apple");
    await seedOrganization(story.id, article.id, "GOOGL", "Google");
    await annotate(article.id, "Apple", 1);
    await annotate(article.id, "Google", 3);

    const response = await request(app()).get(`/api/v1/stories/${story.id}`).set("Authorization", `Bearer ${await token("investor")}`);

    expect(response.status).toBe(200);
    expect(response.body.marketTotal).toBe(2);
    expect(response.body.market.map((panel: { entity: { ticker: string } }) => panel.entity.ticker)).toEqual(["AAPL", "GOOGL"]);
  });

  it("breaks a tie between title matches on mention count, and the rest alphabetically", async () => {
    const publisher = await AppDataSource.getRepository(Publisher).save({ name: "Market Wire", domain: "market.example" });
    const story = await AppDataSource.getRepository(Story).save({
      slug: "chip-race",
      title: "Chip race",
      summary: null,
      category: "technology",
      firstSeenAt: new Date("2026-01-01T00:00:00Z"),
      lastSeenAt: new Date("2026-01-01T00:00:00Z"),
    });
    const article = await AppDataSource.getRepository(Article).save({
      storyId: story.id,
      storyAssignmentStatus: "auto_accepted" as const,
      publisherId: publisher.id,
      // Both title-matched, so mentions decide; neither's name is in the title
      // of the second case below, where the alphabetical tiebreak holds.
      title: "Nvidia and Apple both raise prices",
      url: "https://market.example/chip-prices",
      analysisText: "Boeing was not involved.",
      analysisTextMode: "metadata_only",
      publishedAt: new Date("2026-01-01T00:00:00Z"),
    });
    await seedOrganization(story.id, article.id, "NVDA", "Nvidia");
    await seedOrganization(story.id, article.id, "AAPL", "Apple");
    await seedOrganization(story.id, article.id, "BA", "Boeing");
    await annotate(article.id, "Nvidia", 2);
    await annotate(article.id, "Apple", 1);
    await annotate(article.id, "Boeing", 5);

    const response = await request(app()).get(`/api/v1/stories/${story.id}`).set("Authorization", `Bearer ${await token("investor")}`);

    expect(response.status).toBe(200);
    expect(response.body.market.map((panel: { entity: { ticker: string } }) => panel.entity.ticker)).toEqual(["NVDA", "AAPL", "BA"]);
  });
});
