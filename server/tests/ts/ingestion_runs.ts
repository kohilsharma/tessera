// Writes server/tests/fixtures/ts_ingestion_runs.json: a scenario of runs over the committed RSS captures, and the Article,
// Publisher, run and enrichment rows the reference `runConnector` leaves behind. Needs Docker (Testcontainers Postgres).
// Run (S01-19 recorded this command):
//   cd backend && TZ=UTC NODE_ENV=test npx tsx ../server/tests/ts/ingestion_runs.ts
// Nothing here is computed by the Python port; tests/test_ingestion_run.py replays `steps` and compares with `rows`.
import "../../../backend/node_modules/reflect-metadata";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { PostgreSqlContainer } from "../../../backend/node_modules/@testcontainers/postgresql";
import { AppDataSource } from "../../../backend/src/data-source";
import { IngestionConnector } from "../../../backend/src/entities/IngestionConnector";
import { runConnector } from "../../../backend/src/ingestion/runConnector";

const feeds = resolve(__dirname, "../fixtures/ingestion/rss");

type Step = {
  connector: string;
  feed: string;
  feedProvidesFullText?: boolean;
  // Articles that already exist before the step, at a weaker rung than the feed offers: the feed's sighting enriches them.
  seed?: { url: string; title: string; domain: string; mode: string; text: string | null }[];
};

// Each step is one run. Order matters: later steps see what earlier ones wrote.
const steps: Step[] = [
  {
    connector: "NPR",
    feed: "npr-world.xml",
    seed: [
      // Held weaker than the feed's excerpt: the sighting upgrades it (enrichment).
      { url: "https://www.npr.org/2026/08/30/nx-s1-5946399/africa-dolly-parton-fans", title: "Old headline", domain: "npr.org", mode: "metadata_only", text: null },
      // Held stronger than the feed's excerpt: the sighting must not degrade it (a duplicate).
      { url: "https://www.npr.org/2026/08/30/nx-s1-5949254/lake-ontario-america-doug-ford-trump-sign-google", title: "Held headline", domain: "npr.org", mode: "licensed_full_text", text: "Full body already held." },
    ],
  },
  { connector: "NPR", feed: "npr-world.xml" }, // the same feed again: every item a duplicate
  { connector: "NPR again", feed: "npr-world.xml" }, // a second connector sighting the same URLs: duplicates, not new Articles
  { connector: "WMUK", feed: "wmuk-npr-news.xml" },
  { connector: "BBC", feed: "bbc-world.xml" },
  { connector: "BBC bad", feed: "bbc-world-malformed.xml" },
  { connector: "Guardian", feed: "guardian-world.xml" },
  { connector: "Guardian full text", feed: "guardian-world.xml", feedProvidesFullText: true },
];

const iso = (value: unknown) => (value instanceof Date ? value.toISOString() : value);

async function main() {
  const container = await new PostgreSqlContainer("pgvector/pgvector:pg16")
    .withDatabase("tessera_test")
    .withUsername("tessera")
    .withPassword("tessera")
    .start();
  try {
    AppDataSource.setOptions({ url: container.getConnectionUri() });
    await AppDataSource.initialize();
    await AppDataSource.runMigrations();
    const connectors = new Map<string, IngestionConnector>();
    for (const step of steps) {
      let connector = connectors.get(step.connector);
      if (!connector) {
        connector = await AppDataSource.getRepository(IngestionConnector).save({
          name: step.connector,
          kind: "rss",
          endpoint: `https://feed.example/${step.connector.replace(/\W+/g, "-").toLowerCase()}.xml`,
          enabled: true,
          feedProvidesFullText: step.feedProvidesFullText ?? false,
        });
        connectors.set(step.connector, connector);
      } else if (step.feedProvidesFullText !== undefined) {
        connector.feedProvidesFullText = step.feedProvidesFullText;
        await AppDataSource.getRepository(IngestionConnector).save(connector);
      }
      for (const seed of step.seed ?? []) {
        await AppDataSource.query(`INSERT INTO publishers (name, domain) VALUES ($1, $2) ON CONFLICT (domain) DO NOTHING`, ["Seeded " + seed.domain, seed.domain]);
        await AppDataSource.query(
          `INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt")
           SELECT id, $2, $3, $4, $5, '2026-08-30T00:00:00Z' FROM publishers WHERE domain = $1`,
          [seed.domain, seed.title, seed.url, seed.text, seed.mode],
        );
      }
      const xml = readFileSync(resolve(feeds, step.feed), "utf-8");
      await runConnector(connector, { fetchText: async () => xml });
    }
    const q = (sql: string) => AppDataSource.query(sql) as Promise<Record<string, unknown>[]>;
    const rows = {
      publishers: await q(`SELECT name, domain, "termsClass", leaning, "leaningSource" FROM publishers ORDER BY domain`),
      articles: (
        await q(`SELECT a.url, a.title, a."analysisText", a."analysisTextMode", a."publishedAt", a.tone, a."storyId", a."extractionAttemptedAt",
                        p.domain AS "publisherDomain", c.name AS "connectorName", r."startedAt" AS "runStartedAt"
                   FROM articles a JOIN publishers p ON p.id = a."publisherId"
                   LEFT JOIN ingestion_connectors c ON c.id = a."discoveredByConnectorId"
                   LEFT JOIN ingestion_runs r ON r.id = a."ingestionRunId" ORDER BY a.url`)
      ).map((row) => ({ ...row, publishedAt: iso(row.publishedAt), extractionAttemptedAt: iso(row.extractionAttemptedAt), runStartedAt: undefined, extractionAttemptedAt: row.extractionAttemptedAt !== null })),
      runs: await q(`SELECT "connectorName", status, discovered, inserted, enriched, duplicate, "rejectedByPolicy", failed, "errorSummary", cursor
                       FROM ingestion_runs ORDER BY "startedAt", id`),
      enrichments: await q(`SELECT r."connectorName", a.url FROM ingestion_run_enrichments e JOIN ingestion_runs r ON r.id = e."runId"
                              JOIN articles a ON a.id = e."articleId" ORDER BY r."startedAt", a.url`),
    };
    writeFileSync(resolve(__dirname, "../fixtures/ts_ingestion_runs.json"), JSON.stringify({ steps, rows }, null, 2) + "\n");
    console.log(`runs ${rows.runs.length}, articles ${rows.articles.length}, enrichments ${rows.enrichments.length}`);
  } finally {
    if (AppDataSource.isInitialized) await AppDataSource.destroy();
    await container.stop();
  }
}

main().then(() => process.exit(0)).catch((err) => {
  console.error(err);
  process.exit(1);
});
