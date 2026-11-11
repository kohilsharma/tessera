// Prints the reference's selectEvidence for every Story in DATABASE_URL (read-only: SELECTs only), keyed by Story id.
// Feed the file to `uv run tessera verify-evidence --ts-selection FILE`. Run (S01-14 recorded this command):
//   cd backend && DATABASE_URL=postgres://.../tessera_s0114_a npx tsx ../server/tests/ts/select_evidence_dump.ts > FILE
import { AppDataSource } from "../../../backend/src/data-source";
import { evidenceContentHash, selectEvidence } from "../../../backend/src/generation/evidence";

async function main(): Promise<void> {
  await AppDataSource.initialize();
  const stories: { id: string }[] = await AppDataSource.query(`SELECT "id" FROM "stories" ORDER BY "id"`);
  const out: Record<string, unknown> = {};
  for (const { id } of stories) {
    const selected = await selectEvidence(id);
    out[id] = {
      rows: selected.map((r) => ({
        evidenceId: r.evidenceId, articleId: r.articleId, articleContentHash: r.articleContentHash, title: r.title, url: r.url,
        publishedAt: r.publishedAt.toISOString(), analysisTextMode: r.analysisTextMode, publisherId: r.publisherId,
        publisherName: r.publisherName, publisherDomain: r.publisherDomain, termsClass: r.termsClass, sourceRank: r.sourceRank,
        selectionReason: r.selectionReason, excerpt: r.excerpt,
      })),
      contentHash: evidenceContentHash(selected),
    };
  }
  console.log(JSON.stringify(out));
  await AppDataSource.destroy();
}
main().catch((err) => { console.error(err); process.exit(1); });
