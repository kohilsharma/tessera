// Writes server/tests/fixtures/ts_gdelt_runs.json: a scenario of GKG and DOC runs over the committed captures, and the Article,
// Publisher, annotation, run and enrichment rows the reference `runConnector` leaves behind. Needs Docker (Testcontainers Postgres).
// Run (S01-20 recorded this command):
//   cd backend && TZ=UTC NODE_ENV=test npx tsx ../server/tests/ts/gdelt_runs.ts
// Nothing here is computed by the Python port; tests/test_ingestion_gdelt_run.py replays `steps` and compares with `rows`.
import "../../../backend/node_modules/reflect-metadata";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { PostgreSqlContainer } from "../../../backend/node_modules/@testcontainers/postgresql";
import { strToU8, zipSync } from "../../../backend/node_modules/fflate";
import { AppDataSource } from "../../../backend/src/data-source";
import { IngestionConnector } from "../../../backend/src/entities/IngestionConnector";
import { IngestionRun } from "../../../backend/src/entities/IngestionRun";
import { runConnector } from "../../../backend/src/ingestion/runConnector";

const fixtures = resolve(__dirname, "../fixtures/ingestion");
const GKG_ENDPOINT = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt";
const DOC_ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc?query=semiconductor&timespan=1d";

// What a window's download does: a committed capture (zipped here), an HTML error page inside a zip, something that is not a zip at
// all, or a failed download.
type Window = "ok" | "malformed" | "html" | "notzip" | "refused";
type Step =
  | {
      connector: string;
      kind: "gkg";
      current: string;
      windows: Record<string, Window>;
      // Succeeded runs that already exist for the connector, as cursors (a malformed one is the point).
      priorRuns?: string[];
    }
  | { connector: string; kind: "doc"; endpoint?: string; body: string; seed?: boolean };

// Articles that already exist before the step, as another connector would have left them (RSS reporting).
type Seed = { url: string; title: string; domain: string; mode: string; text: string | null };
const seeds: Record<string, Seed[]> = {
  // RSS found these first, under the document host's own Publisher; GKG names the apex as the source.
  GKG: [
    {
      url: "https://timesofindia.indiatimes.com/city/guwahati/manipur-cm-khemchand-urges-people-to-avoid-bandhs-amid-nrc-demand/articleshow/133635705.cms",
      title: "Manipur CM Khemchand urges people to avoid bandhs amid NRC demand",
      domain: "timesofindia.indiatimes.com",
      mode: "feed_excerpt",
      text: "An excerpt a feed carried.",
    },
    {
      url: "https://www.thehindu.com/news/cities/chennai/the-hindu-in-school-educators-confluence-2026-to-be-held-on-sept-2/article71408318.ece",
      title: "Held headline",
      domain: "thehindu.com",
      mode: "licensed_full_text",
      text: "Full body already held.",
    },
  ],
  DOC: [
    {
      url: "https://www.fool.com/investing/2026/08/30/not-nvidia-not-amd-this-semiconductor-giant-will/",
      title: "Held headline",
      domain: "fool.com",
      mode: "feed_excerpt",
      text: "An excerpt a feed carried.",
    },
  ],
};

const steps: Step[] = [
  { connector: "GKG", kind: "gkg", current: "20260830190000", windows: { "20260830190000": "ok" } },
  // The same rows in the next window: nothing new.
  { connector: "GKG", kind: "gkg", current: "20260830191500", windows: { "20260830191500": "ok" } },
  // A gap: the first missed window will not download, so the cursor holds at 19:15 while the rest still ingest.
  {
    connector: "GKG",
    kind: "gkg",
    current: "20260830200000",
    windows: { "20260830193000": "refused", "20260830194500": "ok", "20260830200000": "ok" },
  },
  // Retried: every window reads this time and the cursor moves to the current one.
  {
    connector: "GKG",
    kind: "gkg",
    current: "20260830200000",
    windows: { "20260830193000": "ok", "20260830194500": "ok", "20260830200000": "ok" },
  },
  { connector: "GKG", kind: "gkg", current: "20260830201500", windows: { "20260830201500": "malformed" } },
  // The only window is an error page: a failed run, and the cursor does not move.
  { connector: "GKG", kind: "gkg", current: "20260830203000", windows: { "20260830203000": "html" } },
  { connector: "GKG", kind: "gkg", current: "20260830203000", windows: { "20260830203000": "notzip" } },
  { connector: "GKG", kind: "gkg", current: "20260830203000", windows: { "20260830203000": "refused" } },
  // Past the two-hour cap: only the current window is read, and the run says how many it dropped.
  { connector: "GKG", kind: "gkg", current: "20260830233000", windows: { "20260830233000": "ok" } },
  // The cursor already names the current window: nothing to download.
  { connector: "GKG", kind: "gkg", current: "20260830233000", windows: {} },
  // Cursors that are not window stamps are skipped when choosing where to resume.
  {
    connector: "GKG prior",
    kind: "gkg",
    current: "20260830193000",
    windows: { "20260830191500": "ok", "20260830193000": "ok" },
    priorRuns: ["20260830190000", "garbage", "zzzzzzzzzzzzzz", "20260830190100", "99999999999999"],
  },
  { connector: "DOC", kind: "doc", body: "artlist.json", seed: true },
  { connector: "DOC", kind: "doc", body: "artlist.json" },
  { connector: "DOC", kind: "doc", body: "artlist-capped.json" },
  // A second connector sighting the same URLs can contribute nothing.
  { connector: "DOC 2", kind: "doc", body: "artlist.json" },
  { connector: "DOC", kind: "doc", body: "{}" },
  { connector: "DOC", kind: "doc", body: '{"articles": []}' },
  { connector: "DOC", kind: "doc", body: "Please limit requests to one every 5 seconds or contact us." },
  { connector: "DOC", kind: "doc", body: '{"articles": null}' },
  { connector: "DOC", kind: "doc", body: '{"articles": [{"url": "https://odd.example/a", "title": "No date"}, {"title": "No url", "seendate": "20260830T000000Z"}, {"url": "ftp://odd.example/b", "title": "Bad scheme", "seendate": "20260830T000000Z"}, {"url": "https://odd.example/c", "title": "Fine one", "seendate": "20260830T000000Z"}, 5]}' },
  { connector: "DOC bad", kind: "doc", endpoint: "https://api.gdeltproject.org/api/v2/doc/doc?timespan=1d", body: "{}" },
];

const iso = (value: unknown) => (value instanceof Date ? value.toISOString() : value);
const read = (path: string) => readFileSync(resolve(fixtures, path), "utf-8");

function windowBytes(window: Window): Uint8Array {
  if (window === "ok") return zipSync({ "w.gkg.csv": strToU8(read("gkg/20260830190000.gkg.csv")) });
  if (window === "malformed") return zipSync({ "w.gkg.csv": strToU8(read("gkg/20260830190000-malformed.gkg.csv")) });
  if (window === "html") return zipSync({ "w.gkg.csv": strToU8("<html><body>Service unavailable</body></html>") });
  if (window === "notzip") return strToU8("<html>Service unavailable</html>");
  throw new Error("connect ECONNREFUSED 127.0.0.1:80");
}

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
        const endpoint = step.kind === "gkg" ? GKG_ENDPOINT : (step.endpoint ?? DOC_ENDPOINT);
        connector = await AppDataSource.getRepository(IngestionConnector).save({
          name: step.connector,
          kind: step.kind === "gkg" ? "gdelt_gkg" : "gdelt_doc",
          endpoint,
          enabled: true,
          feedProvidesFullText: null,
        });
        connectors.set(step.connector, connector);
        for (const seed of seeds[step.connector] ?? []) {
          await AppDataSource.query(`INSERT INTO publishers (name, domain) VALUES ($1, $2) ON CONFLICT (domain) DO NOTHING`, ["Seeded " + seed.domain, seed.domain]);
          await AppDataSource.query(
            `INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt")
             SELECT id, $2, $3, $4, $5, '2026-08-30T00:00:00Z' FROM publishers WHERE domain = $1`,
            [seed.domain, seed.title, seed.url, seed.text, seed.mode],
          );
        }
      }
      if (step.kind === "gkg") {
        for (const [index, cursor] of (step.priorRuns ?? []).entries()) {
          await AppDataSource.getRepository(IngestionRun).save({
            connectorId: connector.id,
            connectorName: connector.name,
            status: "succeeded" as const,
            startedAt: new Date(Date.UTC(2026, 7, 30, 0, 0, index)),
            completedAt: new Date(Date.UTC(2026, 7, 30, 0, 0, index)),
            cursor,
          });
        }
        await runConnector(connector, {
          fetchText: async () => `1 a http://data.gdeltproject.org/gdeltv2/${step.current}.export.CSV.zip\n2 b http://data.gdeltproject.org/gdeltv2/${step.current}.gkg.csv.zip\n`,
          fetchBytes: async (url) => {
            const stamp = /(\d{14})\.gkg\.csv\.zip$/.exec(url)![1];
            const window = step.windows[stamp];
            if (!window) throw new Error(`the run asked for a window the step did not offer: ${stamp}`);
            return windowBytes(window);
          },
        });
      } else {
        const body = step.body.endsWith(".json") ? read(`doc/${step.body}`) : step.body;
        await runConnector(connector, { fetchText: async () => "", fetchDoc: async () => body });
      }
    }
    const q = (sql: string) => AppDataSource.query(sql) as Promise<Record<string, unknown>[]>;
    const rows = {
      publishers: await q(`SELECT name, domain, "termsClass", leaning, "leaningSource" FROM publishers ORDER BY domain`),
      articles: (
        await q(`SELECT a.url, a.title, a."analysisText", a."analysisTextMode", a."publishedAt", a.tone, a."storyId",
                        p.domain AS "publisherDomain", c.name AS "connectorName"
                   FROM articles a JOIN publishers p ON p.id = a."publisherId"
                   LEFT JOIN ingestion_connectors c ON c.id = a."discoveredByConnectorId" ORDER BY a.url`)
      ).map((row) => ({ ...row, publishedAt: iso(row.publishedAt) })),
      // The jsonb as text, so `12` against `12.0` and SQL NULL against JSON `null` both show.
      annotations: await q(`SELECT a.url, g.kind, g."surfaceName", g."charOffset", g."locationDetail"::text AS "locationDetail",
                                   g."locationDetail" IS NULL AS "detailIsSqlNull"
                              FROM gkg_annotations g JOIN articles a ON a.id = g."articleId"
                             ORDER BY a.url, g.kind, g."charOffset", g."surfaceName"`),
      runs: await q(`SELECT "connectorName", status, discovered, inserted, enriched, duplicate, "rejectedByPolicy", failed, "errorSummary", cursor
                       FROM ingestion_runs ORDER BY "startedAt", id`),
      enrichments: await q(`SELECT r."connectorName", a.url FROM ingestion_run_enrichments e JOIN ingestion_runs r ON r.id = e."runId"
                              JOIN articles a ON a.id = e."articleId" ORDER BY r."startedAt", r.id, a.url`),
    };
    writeFileSync(resolve(__dirname, "../fixtures/ts_gdelt_runs.json"), JSON.stringify({ steps, seeds, rows }, null, 2) + "\n");
    console.log(`runs ${rows.runs.length}, articles ${rows.articles.length}, annotations ${rows.annotations.length}, enrichments ${rows.enrichments.length}`);
  } finally {
    if (AppDataSource.isInitialized) await AppDataSource.destroy();
    await container.stop();
  }
}

main().then(() => process.exit(0)).catch((err) => {
  console.error(err);
  process.exit(1);
});
