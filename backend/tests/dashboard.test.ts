import "reflect-metadata";
import bcrypt from "bcryptjs";
import { describe, expect, it } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { AppDataSource } from "../src/data-source";
import { User } from "../src/entities/User";
import { Article } from "../src/entities/Article";
import { IngestionConnector } from "../src/entities/IngestionConnector";
import { Publisher } from "../src/entities/Publisher";
import { IntelligenceBrief } from "../src/entities/IntelligenceBrief";
import { Story } from "../src/entities/Story";
import { signToken } from "../src/auth/jwt";
import { EMBEDDING_DIMENSIONS } from "../src/embeddings/EmbeddingProvider";
import { toVectorLiteral } from "../src/embeddings/pgvector";
import { leaningFor } from "../src/lib/publisherLeaning";
import { setupTestDb } from "./setupTestDb";

setupTestDb();

const app = () => createApp();

async function registerAndLogin(email: string, role: "student" | "investor"): Promise<string> {
  const res = await request(app()).post("/api/v1/auth/register").send({ email, password: "correct-horse", role });
  return res.body.token as string;
}

// Admin is assigned, never self-registered (auth.test.ts already proves the API
// rejects role: "admin" at register), so an admin fixture is created directly.
async function createAdminToken(email: string): Promise<string> {
  const passwordHash = await bcrypt.hash("correct-horse", 10);
  const user = await AppDataSource.getRepository(User).save({ email, passwordHash, role: "admin" });
  return signToken({ sub: user.id, role: user.role });
}

function createPublisher(domain: string): Promise<Publisher> {
  return AppDataSource.getRepository(Publisher).save({ name: domain, domain });
}

function createStory(slug: string, title: string): Promise<Story> {
  return AppDataSource.getRepository(Story).save({
    slug,
    title,
    summary: null,
    category: "technology",
    firstSeenAt: new Date("2026-01-02T00:00:00Z"),
    lastSeenAt: new Date("2026-01-09T00:00:00Z"),
  });
}

// A member of a Story as the reader-facing surfaces see one: accepted, carrying
// analysis text, and embedded. Each of those is a condition the Investor register
// below turns on, so each is a parameter here.
let nextMember = 0;
async function createMember(fields: {
  storyId: string;
  publisherId: string;
  title: string;
  status?: "auto_accepted" | "pending_review";
  embedded?: boolean;
  vector?: number[];
}): Promise<Article> {
  nextMember += 1;
  const article = await AppDataSource.getRepository(Article).save({
    storyId: fields.storyId,
    storyAssignmentStatus: fields.status ?? ("auto_accepted" as const),
    storyAssignmentScore: 0.9,
    publisherId: fields.publisherId,
    title: fields.title,
    url: `https://member-${nextMember}.example/report`,
    analysisText: `${fields.title} body text`,
    analysisTextMode: "manual_fixture",
    publishedAt: new Date("2026-01-05T00:00:00Z"),
  });
  if (fields.embedded !== false) {
    const vector = fields.vector ?? new Array<number>(EMBEDDING_DIMENSIONS).fill(0);
    if (!fields.vector) vector[nextMember % EMBEDDING_DIMENSIONS] = 1;
    await AppDataSource.query(`UPDATE "articles" SET "embedding" = $1::vector WHERE "id" = $2`, [
      toVectorLiteral(vector),
      article.id,
    ]);
  }
  return article;
}

describe("dashboard RBAC", () => {
  it("rejects an unauthenticated request with 401", async () => {
    const res = await request(app()).get("/api/v1/dashboard/student");
    expect(res.status).toBe(401);
  });

  it("lets a Student read the Student dashboard and blocks Investor/Admin", async () => {
    const token = await registerAndLogin("student-dash@example.com", "student");

    // A Brief is one Story plus the generation it froze (chapter 04), so even a
    // dashboard fixture has to stand one up first.
    const story = await createStory("student-dash-brief-story", "Dashboard Brief Story");
    const brief = await request(app())
      .post("/api/v1/briefs")
      .set("Authorization", `Bearer ${token}`)
      .send({ title: "Study Brief", category: "technology", storyId: story.id });

    const own = await request(app()).get("/api/v1/dashboard/student").set("Authorization", `Bearer ${token}`);
    expect(own.status).toBe(200);
    expect(own.body).toMatchObject({
      role: "student",
      studyCollections: [{ id: brief.body.id, title: "Study Brief", category: "technology" }],
    });

    const investor = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);
    expect(investor.status).toBe(403);

    const admin = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);
    expect(admin.status).toBe(403);

    // Taken down again: the Investor tests below assert against an empty corpus,
    // and this file's tests share the database.
    await AppDataSource.getRepository(IntelligenceBrief).delete({ id: brief.body.id });
    await AppDataSource.getRepository(Story).delete({ id: story.id });
  });

  it("lets an Investor read the Investor dashboard and blocks Student/Admin", async () => {
    const token = await registerAndLogin("investor-dash@example.com", "investor");

    const own = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);
    expect(own.status).toBe(200);
    expect(own.body.role).toBe("investor");
    expect(own.body.sectors).toEqual([]);

    const student = await request(app()).get("/api/v1/dashboard/student").set("Authorization", `Bearer ${token}`);
    expect(student.status).toBe(403);

    const admin = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);
    expect(admin.status).toBe(403);
  });

  it("rolls the corpus up by sector for an Investor", async () => {
    const token = await registerAndLogin("investor-sectors@example.com", "investor");
    const publisher = await AppDataSource.getRepository(Publisher).save({
      name: "Sector Wire",
      domain: "sector-wire.example",
    });
    const story = await AppDataSource.getRepository(Story).save({
      slug: "sector-rollup-story",
      title: "Chip capacity expands",
      summary: null,
      category: "technology",
      firstSeenAt: new Date("2026-01-02T00:00:00Z"),
      lastSeenAt: new Date("2026-01-02T00:00:00Z"),
    });
    await AppDataSource.getRepository(Article).save({
      storyId: story.id,
      storyAssignmentStatus: "auto_accepted" as const,
      publisherId: publisher.id,
      title: "Fab announces new line",
      url: "https://sector-wire.example/fab-line",
      analysisText: "A new packaging line.",
      analysisTextMode: "manual_fixture",
      publishedAt: new Date("2026-01-02T00:00:00Z"),
    });

    const res = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    expect(res.body.sectors).toContainEqual({ category: "technology", storyCount: 1, articleCount: 1 });
  });

  // #56: the Investor surface's way into the consensus/contradiction reading. The
  // register promises a Story that *can* be read comparatively, so it applies the
  // same eligibility the generation endpoint applies — accepted membership, analysis
  // text, an embedding — and the same minimum of two distinct Publishers.
  it("registers the Stories an Investor can read comparatively, and only those", async () => {
    const token = await registerAndLogin("investor-comparable@example.com", "investor");
    const one = await createPublisher("comparable-one.example");
    const two = await createPublisher("comparable-two.example");

    const comparable = await createStory("compare-two-outlets", "Interconnector timetable slips");
    await createMember({ storyId: comparable.id, publisherId: one.id, title: "Timetable slips to 2029" });
    await createMember({ storyId: comparable.id, publisherId: two.id, title: "Operator confirms new date" });

    // Newest movement first: an Investor reads what moved this morning, and the
    // register is capped, so the ordering decides what reaches the page at all.
    // Both Stories are unrated and hold two Publishers, so the balance rank ties
    // and lastUpdatedAt decides (chapter 06 item 5).
    const older = await createStory("compare-older", "Earlier comparable Story");
    await AppDataSource.getRepository(Story).update(older.id, {
      lastSeenAt: new Date("2026-01-03T00:00:00Z"),
      lastUpdatedAt: new Date("2026-01-03T00:00:00Z"),
    });
    await createMember({ storyId: older.id, publisherId: one.id, title: "First filing on the older story" });
    await createMember({ storyId: older.id, publisherId: two.id, title: "Second filing on the older story" });

    // One newsroom is not a comparison, whatever it filed.
    const alone = await createStory("compare-one-outlet", "Single outlet on the tariff review");
    await createMember({ storyId: alone.id, publisherId: one.id, title: "Tariff review opens" });
    await createMember({ storyId: alone.id, publisherId: one.id, title: "Tariff review continues" });

    // A proposal is a machine's guess (#50): it cannot ground a claim, so it cannot
    // make a second publisher either.
    const proposed = await createStory("compare-pending", "Second outlet only proposed");
    await createMember({ storyId: proposed.id, publisherId: one.id, title: "First word on the audit" });
    await createMember({
      storyId: proposed.id,
      publisherId: two.id,
      title: "Possibly the same audit",
      status: "pending_review",
    });

    // Fails closed exactly where evidence selection does: with no vector Tessera
    // cannot tell an independent newsroom from the same wire report twice (#54).
    const unembedded = await createStory("compare-unembedded", "Awaiting the next clustering run");
    await createMember({ storyId: unembedded.id, publisherId: one.id, title: "Filed but unembedded", embedded: false });
    await createMember({ storyId: unembedded.id, publisherId: two.id, title: "Also unembedded", embedded: false });

    // Two mastheads carrying one wire report are one newsroom after evidence selection,
    // so the dashboard must not route to a generation request that will refuse them.
    const wireOnly = await createStory("compare-wire-copy", "One wire report under two mastheads");
    const wireVector = new Array<number>(EMBEDDING_DIMENSIONS).fill(0);
    wireVector[0] = 1;
    await createMember({
      storyId: wireOnly.id,
      publisherId: one.id,
      title: "Wire filing under the first masthead",
      vector: wireVector,
    });
    await createMember({
      storyId: wireOnly.id,
      publisherId: two.id,
      title: "Wire filing under the second masthead",
      vector: wireVector,
    });

    const res = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    expect(res.body.comparableStories).toContainEqual({
      id: comparable.id,
      title: "Interconnector timetable slips",
      category: "technology",
      publisherCount: 2,
      lastSeenAt: comparable.lastSeenAt.toISOString(),
      // Both Publishers are unrated, and the composition says so rather than
      // silently dropping the Story (chapter 06 item 5).
      coverageSpectrum: { left: 0, centre: 0, right: 0, unrated: 2, total: 2, blindspot: null },
    });
    const listed = res.body.comparableStories.map((story: { id: string }) => story.id);
    expect(listed.indexOf(comparable.id)).toBeLessThan(listed.indexOf(older.id));
    expect(listed).not.toContain(alone.id);
    expect(listed).not.toContain(proposed.id);
    expect(listed).not.toContain(unembedded.id);
    expect(listed).not.toContain(wireOnly.id);
  });

  // Chapter 06 item 5: ranked by coverage balance, never filtered on it. The
  // curated corpus publishers are unrated by definition, so a strict balance
  // filter would empty the register — a single-sided Story ranks below a
  // balanced one and an unrated one below both, and all three still appear.
  it("ranks ready-to-analyse Stories by coverage balance without emptying the register", async () => {
    const token = await registerAndLogin("investor-balance@example.com", "investor");
    const guardian = await AppDataSource.getRepository(Publisher).save({
      name: "The Guardian", domain: "balance-guardian.example", ...leaningFor("theguardian.com"),
    });
    const fox = await AppDataSource.getRepository(Publisher).save({
      name: "Fox News", domain: "balance-fox.example", ...leaningFor("foxnews.com"),
    });
    const aljazeera = await AppDataSource.getRepository(Publisher).save({
      name: "Al Jazeera", domain: "balance-aljazeera.example", ...leaningFor("aljazeera.com"),
    });
    const plain = await createPublisher("balance-plain.example");

    const balanced = await createStory("balance-two-sides", "Balanced across the spectrum");
    await createMember({ storyId: balanced.id, publisherId: guardian.id, title: "Left filing on the ruling" });
    await createMember({ storyId: balanced.id, publisherId: fox.id, title: "Right filing on the ruling" });
    await createMember({ storyId: balanced.id, publisherId: guardian.id, title: "Second filing from the same left Publisher" });
    await createMember({ storyId: balanced.id, publisherId: guardian.id, title: "Third filing from the same left Publisher" });
    await createMember({ storyId: balanced.id, publisherId: plain.id, title: "Pending reporting does not add a Publisher", status: "pending_review" });

    const singleSided = await createStory("balance-one-side", "Only the left covers this");
    await createMember({ storyId: singleSided.id, publisherId: guardian.id, title: "One left filing" });
    await createMember({ storyId: singleSided.id, publisherId: aljazeera.id, title: "Another left filing" });

    const unrated = await createStory("balance-unrated", "Nobody here is rated");
    const plainTwo = await createPublisher("balance-plain-two.example");
    await createMember({ storyId: unrated.id, publisherId: plain.id, title: "Unrated filing one" });
    await createMember({ storyId: unrated.id, publisherId: plainTwo.id, title: "Unrated filing two" });

    const res = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    // The register is shared with the earlier test's unrated Stories, so the
    // assertion is the order between these three, not the whole list.
    const order = res.body.comparableStories.map((story: { id: string }) => story.id);
    const byId = new Map<string, { coverageSpectrum: { left: number; right: number; unrated: number; total: number } }>(
      res.body.comparableStories.map((story: { id: string; coverageSpectrum: { left: number; right: number; unrated: number; total: number } }) => [story.id, story]),
    );
    expect(order).toContain(balanced.id);
    expect(order).toContain(singleSided.id);
    expect(order).toContain(unrated.id);
    expect(order.indexOf(balanced.id)).toBeLessThan(order.indexOf(singleSided.id));
    expect(order.indexOf(singleSided.id)).toBeLessThan(order.indexOf(unrated.id));
    expect(byId.get(balanced.id)!.coverageSpectrum).toMatchObject({ left: 1, right: 1, total: 2 });
    expect(byId.get(singleSided.id)!.coverageSpectrum).toMatchObject({ left: 2, total: 2 });
    expect(byId.get(unrated.id)!.coverageSpectrum).toMatchObject({ left: 0, unrated: 2, total: 2 });
  });

  // requireAuth resolves identity and role from the users row, not the token's
  // claims, so a 24h token stops carrying authority the moment the row changes.
  it("stops honouring a token once its user is deleted", async () => {
    const email = "deleted-dash@example.com";
    const token = await registerAndLogin(email, "student");
    await AppDataSource.getRepository(User).delete({ email });

    const res = await request(app()).get("/api/v1/dashboard/student").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(401);
  });

  it("authorises off the stored role, not the role the token was signed with", async () => {
    const email = "demoted-dash@example.com";
    const token = await registerAndLogin(email, "student");
    await AppDataSource.getRepository(User).update({ email }, { role: "investor" });

    const stale = await request(app()).get("/api/v1/dashboard/student").set("Authorization", `Bearer ${token}`);
    expect(stale.status).toBe(403);

    const current = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);
    expect(current.status).toBe(200);
  });

  it("lets an Admin read the Admin dashboard's role counts and blocks Student/Investor", async () => {
    await registerAndLogin("admin-count-student@example.com", "student");
    await registerAndLogin("admin-count-investor@example.com", "investor");
    const token = await createAdminToken("admin-dash@example.com");

    const own = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);
    expect(own.status).toBe(200);
    expect(own.body.role).toBe("admin");
    expect(own.body.userCounts.student).toBeGreaterThanOrEqual(1);
    expect(own.body.userCounts.investor).toBeGreaterThanOrEqual(1);
    expect(own.body.userCounts.admin).toBeGreaterThanOrEqual(1);

    const student = await request(app()).get("/api/v1/dashboard/student").set("Authorization", `Bearer ${token}`);
    expect(student.status).toBe(403);

    const investor = await request(app()).get("/api/v1/dashboard/investor").set("Authorization", `Bearer ${token}`);
    expect(investor.status).toBe(403);
  });

  // Story 12: the Admin dashboard is an operator surface over seeded connectors
  // and publishers, not just a user-count readout.
  it("lists seeded connectors and publishers for an Admin", async () => {
    const token = await createAdminToken("admin-operator@example.com");
    await AppDataSource.getRepository(IngestionConnector).save({
      name: "Operator RSS",
      kind: "rss",
      endpoint: "https://operator.example/feed.xml",
      enabled: false,
    });
    const publisher = await AppDataSource.getRepository(Publisher).save({
      name: "Operator Press",
      domain: "operator-press.example",
    });

    const res = await request(app()).get("/api/v1/dashboard/admin").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    expect(res.body.connectors).toContainEqual(
      expect.objectContaining({ name: "Operator RSS", kind: "rss", enabled: false }),
    );
    // Chapter 07 item 5: publishers arrive as a page of the corpus rather than
    // the whole array, so the register's rows live in `items`.
    expect(res.body).not.toHaveProperty("publishers");
    const publishers = await request(app()).get("/api/v1/admin/publishers").set("Authorization", `Bearer ${token}`);
    expect(publishers.body.items).toContainEqual({
      id: publisher.id,
      name: "Operator Press",
      domain: "operator-press.example",
      // Story 20: an operator can see which sources are cleared, and this one is
      // at the default — `licensed` since ADR-0032.
      termsClass: "licensed",
      // #85: an invented demo domain is one AllSides has not rated, and the
      // console says so rather than filling the gap in.
      leaning: null,
      articleCount: 0,
    });
  });

  // #85 / ADR-0035. The rating is a cited claim about a publisher, so what the
  // console receives is the rating *and* its credit — never the bare verdict.
  it("serves an Admin a rated publisher with the source that published the rating", async () => {
    const token = await createAdminToken("admin-ratings@example.com");
    const publisher = await AppDataSource.getRepository(Publisher).save({
      name: "Fox News",
      domain: "foxnews.com",
      ...leaningFor("foxnews.com"),
    });

    const res = await request(app()).get("/api/v1/admin/publishers").set("Authorization", `Bearer ${token}`);

    expect(res.status).toBe(200);
    const served = res.body.items.find((row: { id: string }) => row.id === publisher.id);
    expect(served.leaning).toEqual({
      rating: "right",
      label: "Right",
      band: "right",
      source: expect.objectContaining({ name: "AllSides", licence: "CC BY-NC 4.0" }),
    });
  });
});
