import "reflect-metadata";
import bcrypt from "bcryptjs";
import { beforeEach, describe, expect, it } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { AppDataSource } from "../src/data-source";
import { Article } from "../src/entities/Article";
import { IngestionConnector } from "../src/entities/IngestionConnector";
import { IngestionRun } from "../src/entities/IngestionRun";
import { Publisher } from "../src/entities/Publisher";
import { User } from "../src/entities/User";
import { signToken } from "../src/auth/jwt";
import { runConnector, type FetchText } from "../src/ingestion/runConnector";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { acceptedMembership } from "../src/lib/storyMembership";
import { setCacheClientForTests } from "../src/lib/cache";
import { setupTestDb } from "./setupTestDb";

// Chapter 07 (the admin console) — the checks its own items name: RSS-only
// connector creation on both sides, run drill-down counts that land on exactly
// the rows they counted, a paginated publishers register with the corpus-wide
// max, and a counts panel whose numbers agree with the database.

setupTestDb();

const app = () => createApp();

// The feeds the run tests reuse: committed captures of real feeds, read through
// the injected fetcher so no network is touched.
const fixture =
  (name: string): FetchText =>
  () =>
    readFile(join(__dirname, "fixtures", "rss", name), "utf-8");

async function createAdminToken(email: string): Promise<string> {
  const passwordHash = await bcrypt.hash("correct-horse", 10);
  const user = await AppDataSource.getRepository(User).save({ email, passwordHash, role: "admin" });
  return signToken({ sub: user.id, role: user.role });
}

async function createRssConnector(name: string): Promise<IngestionConnector> {
  return AppDataSource.getRepository(IngestionConnector).save({
    name,
    kind: "rss",
    endpoint: `https://${name.toLowerCase().replace(/\W+/g, "-")}.example/feed.xml`,
    enabled: true,
  });
}

describe("connector creation is RSS-only (chapter 07 item 1)", () => {
  it("refuses a create with a non-RSS kind, saying why", async () => {
    const token = await createAdminToken("admin-rss-only@example.com");
    const res = await request(app())
      .post("/api/v1/ingestion/connectors")
      .set("Authorization", `Bearer ${token}`)
      .send({ name: "A second firehose", kind: "gdelt_doc", endpoint: "http://example.invalid/doc" });
    expect(res.status).toBe(422);
    // A message saying why, not a bare validation error — the operator is being
    // told the model of what can be created, not scolded for a field.
    expect(res.body.error).toContain('kind "rss"');
    expect(await AppDataSource.getRepository(IngestionConnector).countBy({ name: "A second firehose" })).toBe(0);
  });

  it("still patches an existing non-RSS connector, and refuses nothing on edit", async () => {
    const token = await createAdminToken("admin-rss-edit@example.com");
    const doc = await AppDataSource.getRepository(IngestionConnector).save({
      name: "Chapter 07 DOC",
      kind: "gdelt_doc",
      endpoint: "http://example.invalid/doc",
      enabled: true,
    });

    const res = await request(app())
      .patch(`/api/v1/ingestion/connectors/${doc.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ endpoint: "http://example.invalid/doc?query=chips" });
    expect(res.status).toBe(200);
    expect(res.body.endpoint).toBe("http://example.invalid/doc?query=chips");
    // `enabled` is the one field the seed never reclaims, so disabling the
    // firehose is exactly the control edit exists to give.
    const off = await request(app())
      .patch(`/api/v1/ingestion/connectors/${doc.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ enabled: false });
    expect(off.status).toBe(200);
    expect(off.body.enabled).toBe(false);
  });
});

describe("run drill-down (chapter 07 item 4)", () => {
  beforeEach(async () => {
    await AppDataSource.query(`TRUNCATE "articles", "publishers", "ingestion_runs", "ingestion_run_enrichments" CASCADE`);
  });

  // The chapter's own rule, asserted on both counters through the drill-down
  // endpoint the console links to — not only against the tables — so the check
  // is the one an operator's click performs. Enrichment is staged the way the
  // pass writes it: a metadata_only row at a canonical URL the feed then
  // carries, so the RSS sighting lifts it to feed_excerpt and counts one
  // enrichment.
  it("links a run to exactly the articles it inserted and enriched", async () => {
    const enriching = await createRssConnector("Chapter 07 Enriching");
    const publisher = await AppDataSource.getRepository(Publisher).save({
      name: "BBC News",
      domain: "bbc.co.uk",
    });
    await AppDataSource.getRepository(Article).save({
      storyId: null,
      publisherId: publisher.id,
      title: "Iceland votes against restarting EU membership talks",
      url: "https://www.bbc.co.uk/news/articles/c70le8ed1plo",
      analysisText: null,
      analysisTextMode: "metadata_only",
      publishedAt: new Date("2026-08-30T14:45:05Z"),
    });

    const run = await runConnector(enriching, { fetchText: fixture("bbc-world.xml") });

    expect(run!.inserted).toBe(2);
    expect(run!.enriched).toBe(1);

    const token = await createAdminToken("admin-drill@example.com");
    // The count and the drill-down list are equal, for both counters — the
    // chapter's rule, checked through the route the console's link opens.
    const insertedPage = await request(app())
      .get(`/api/v1/ingestion/runs/${run!.id}/articles?kind=inserted`)
      .set("Authorization", `Bearer ${token}`);
    expect(insertedPage.status).toBe(200);
    expect(insertedPage.body.total).toBe(run!.inserted);
    expect(insertedPage.body.items).toHaveLength(run!.inserted);

    const enrichedPage = await request(app())
      .get(`/api/v1/ingestion/runs/${run!.id}/articles?kind=enriched`)
      .set("Authorization", `Bearer ${token}`);
    expect(enrichedPage.status).toBe(200);
    expect(enrichedPage.body.total).toBe(run!.enriched);
    expect(enrichedPage.body.items).toHaveLength(run!.enriched);

    // The row carries the membership label rather than a filter: nothing in
    // this run is in a Story yet, so the label says so rather than the row
    // quietly vanishing.
    expect(enrichedPage.body.items[0].story).toBeNull();

    // The console's flag: a run whose articles exist and are linked says so.
    const res = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);
    expect(res.status).toBe(200);
    const runSummary = res.body.ingestionRuns.find((row: { id: string }) => row.id === run!.id);
    expect(runSummary.articlesLinked).toBe(true);
  });

  it("marks a pre-linkage run's articles unattributable rather than linking", async () => {
    const run = await AppDataSource.getRepository(IngestionRun).save({
      status: "succeeded",
      startedAt: new Date(),
      completedAt: new Date(),
      discovered: 5,
      inserted: 5,
      connectorName: "Ancient connector",
    });
    // Rows exist but no run record can honestly claim them.
    const publisher = await AppDataSource.getRepository(Publisher).save({
      name: "Old Press",
      domain: "old-press.example",
    });
    await AppDataSource.getRepository(Article).save({
      publisherId: publisher.id,
      title: "A pre-migration article",
      url: "https://old-press.example/pre",
      analysisText: "text",
      analysisTextMode: "feed_excerpt",
      publishedAt: new Date("2026-01-01T00:00:00Z"),
    });

    const token = await createAdminToken("admin-unattributable@example.com");
    const res = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);
    const runSummary = res.body.ingestionRuns.find((row: { id: string }) => row.id === run.id);
    expect(runSummary.articlesLinked).toBe(false);
  });
});

describe("the publishers register page (chapter 07 item 5)", () => {
  it("keeps the Publisher read Admin-only and validates its own page", async () => {
    expect((await request(app()).get("/api/v1/admin/publishers")).status).toBe(401);
    for (const role of ["student", "investor"] as const) {
      const user = await AppDataSource.getRepository(User).save({ email: `publisher-${role}@example.com`, passwordHash: "unused", role });
      const token = signToken({ sub: user.id, role });
      expect((await request(app()).get("/api/v1/admin/publishers").set("Authorization", `Bearer ${token}`)).status).toBe(403);
    }
    const token = await createAdminToken("admin-publisher-validation@example.com");
    for (const page of ["0", "-1", "1.5", "wrong"]) {
      const res = await request(app()).get(`/api/v1/admin/publishers?page=${page}`).set("Authorization", `Bearer ${token}`);
      expect(res.status).toBe(422);
      expect(res.body.error).toBe("page must be a positive integer");
    }
  });

  it("returns at most the page size, and the corpus-wide max in the payload", async () => {
    const token = await createAdminToken("admin-publishers@example.com");
    // 25 publishers, so page 1 of 20 leaves 5 behind and the corpus max is
    // distinguishable from the page's own widest row.
    for (let i = 0; i < 25; i += 1) {
      await AppDataSource.getRepository(Publisher).save({
        name: `Chapter 07 Press ${i}`,
        domain: `ch07-press-${i}.example`,
      });
    }
    const widest = await AppDataSource.getRepository(Publisher).save({
      name: "Chapter 07 Widest",
      domain: "ch07-widest.example",
    });
    await AppDataSource.query(
      `INSERT INTO "articles" ("publisherId", "title", "url", "analysisTextMode", "publishedAt")
       SELECT $1, 'Article ' || g, 'https://ch07-widest.example/' || g, 'metadata_only', now()
       FROM generate_series(1, 12) g`,
      [widest.id],
    );

    const res = await request(app()).get("/api/v1/admin/publishers").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    expect(res.body.items.length).toBeLessThanOrEqual(20);
    // The suite shares one database, so the total is a floor, but the max is
    // exact: it must equal a direct max over every publisher's article count,
    // not whatever this page's own widest row happens to hold.
    expect(res.body.total).toBeGreaterThanOrEqual(26);
    const directMax = await AppDataSource.query(
      `SELECT COALESCE(MAX(count), 0)::int AS max FROM (SELECT COUNT(a.id) AS count FROM "publishers" p LEFT JOIN "articles" a ON a."publisherId" = p."id" GROUP BY p."id") t`,
    );
    expect(res.body.corpusWidestArticleCount).toBe(Number(directMax[0].max));
    expect(res.body.corpusWidestArticleCount).toBeGreaterThanOrEqual(12);
    expect(res.body.items).toHaveLength(20);
    const second = await request(app()).get("/api/v1/admin/publishers?page=2").set("Authorization", `Bearer ${token}`);
    expect(second.body).toMatchObject({ page: 2, pageSize: 20, total: res.body.total, corpusWidestArticleCount: res.body.corpusWidestArticleCount });
    const firstIds = res.body.items.map((row: { id: string }) => row.id);
    expect(second.body.items.some((row: { id: string }) => firstIds.includes(row.id))).toBe(false);
    const widestOnly = await request(app()).get("/api/v1/admin/publishers?q=chAPTER%2007%20wiDEST").set("Authorization", `Bearer ${token}`);
    expect(widestOnly.body).toMatchObject({ total: 1, q: "chAPTER 07 wiDEST", items: [{ id: widest.id, articleCount: 12 }] });

  });

  it("narrows by name server-side through the register's search", async () => {
    const token = await createAdminToken("admin-publisher-search@example.com");
    await AppDataSource.getRepository(Publisher).save([
      { name: "Needle Daily", domain: "needle-daily.example" },
      { name: "Needle Weekly", domain: "needle-weekly.example" },
      { name: " haystack Gazette", domain: "haystack.example" },
    ]);

    const res = await request(app())
      .get("/api/v1/admin/publishers?q=needle")
      .set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    expect(res.body.total).toBe(2);
    expect(res.body.items.map((row: { name: string }) => row.name)).toContain("Needle Daily");
  });
});

describe("the corpus counts panel (chapter 07 item 8)", () => {
  // The cache must not let one test read another's counts: Redis is not in the
  // test stack, but the override exists and is set to nothing per test.
  beforeEach(() => {
    setCacheClientForTests(null);
  });

  it("agrees with a direct query on the clustered-article count", async () => {
    const direct = await AppDataSource.query(
      `SELECT COUNT(*)::int AS n FROM "articles" WHERE ${acceptedMembership("articles")}`,
    );
    const token = await createAdminToken("admin-counts@example.com");
    const res = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    const panelClustered = res.body.corpusCounts.analysisModes.reduce(
      (sum: number, row: { clusteredCount: number }) => sum + row.clusteredCount,
      0,
    );
    expect(panelClustered).toBe(Number(direct[0].n));
  });

  it("states every analysis mode, including the ones with no rows", async () => {
    const token = await createAdminToken("admin-counts-modes@example.com");
    const res = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);

    const modes = res.body.corpusCounts.analysisModes.map((row: { mode: string }) => row.mode);
    expect(modes).toEqual([
      "metadata_only",
      "feed_excerpt",
      "api_content",
      "licensed_full_text",
      "manual_fixture",
    ]);
  });
});
