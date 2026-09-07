import { AppDataSource } from "../data-source";
import { Article, type AnalysisTextMode } from "../entities/Article";
import type { ConnectorKind } from "../entities/IngestionConnector";

// #45. The GKG firehose is unbounded — one window every 15 minutes, forever, at
// ~656 rows and ~68 annotation occurrences each — so what it leaves behind ages
// out on a rolling window and disk use has a ceiling. #46 put the DOC API on the
// same footing: it produces the same text-free metadata rows, up to 250 of them
// per run, on the same 15-minute tick.
//
// Bounded on when the row was *stored*, not on `publishedAt`: the ceiling is on
// ingest volume, which is what actually consumes disk, and a document GDELT
// reports with an old timestamp would otherwise be inserted, pruned, and inserted
// again by the next window that carries it.
export const GDELT_RETENTION_DAYS = 7;

// The GDELT-sourced kinds, named rather than inferred: RSS reporting arrives with
// an excerpt and is never firehose metadata, so it is out of scope by kind as well
// as by text mode.
const EXPIRING_KINDS: ConnectorKind[] = ["gdelt_gkg", "gdelt_doc"];

// Deliberately narrow: only rows a GDELT connector discovered *and* that nothing has
// since enriched with text. ADR-0024's ladder makes that second half one column —
// anything above `metadata_only` is reporting Tessera acquired rather than
// firehose metadata, so a GKG row an RSS feed later gave an excerpt to outlives
// the window, and an RSS-discovered Article is never touched at all.
//
// GKG Annotations go with the Article (ON DELETE CASCADE, migration 1755750000000)
// and are the bulk of the bytes.
//
// ponytail: one unbatched DELETE per tick, no LIMIT. The ceiling is a first pass
// over a backlog — a database restored from a week-old dump deletes everything at
// once and holds the locks while it does. Deleting in batches, or by
// `createdAt`-ordered slices, is the upgrade if a pass ever takes long enough to
// notice; each subsequent tick only ever covers a window's worth of rows.
export async function pruneExpiredGdeltArticles(): Promise<number> {
  const cutoff = new Date(Date.now() - GDELT_RETENTION_DAYS * 24 * 60 * 60 * 1000);
  const pruned = await AppDataSource.getRepository(Article)
    .createQueryBuilder()
    .delete()
    .where(`"createdAt" < :cutoff`, { cutoff })
    .andWhere(`"analysisTextMode" = :mode`, {
      mode: "metadata_only" satisfies AnalysisTextMode,
    })
    // The `metadata_only` clause above is what excludes the curated corpus, which
    // seeds as `manual_fixture` (ADR-0007) — so a null connector here is not a
    // fixture. It is a GDELT row whose connector an Admin deleted (#99): the
    // Article survives by ON DELETE SET NULL, and without the null arm it would
    // never match a kind again, leaving the firehose's disk bound with a hole
    // exactly as wide as every connector ever removed. The kinds are bound rather
    // than inlined so tsc still checks them against the union.
    .andWhere(
      `("discoveredByConnectorId" IS NULL OR "discoveredByConnectorId" IN (SELECT id FROM ingestion_connectors WHERE kind IN (:...kinds)))`,
      { kinds: EXPIRING_KINDS },
    )
    // Both references below are ON DELETE CASCADE and this runs unattended every
    // 15 minutes, so without these two clauses retention would one day silently
    // take evidence out of a Story or a citation out of a frozen analysis.
    // Nothing clusters or cites a metadata_only row yet — Phase 3 is what will.
    //
    // ponytail: the ceiling is that a clustered or cited row then has no expiry at
    // all, so the firehose's disk bound has a hole in it exactly as wide as what
    // Phase 3 clusters. Refusing to delete is the safe side of that trade; what
    // evidence retention should be is ADR territory for Phase 3, not a default to
    // guess here.
    .andWhere(`"storyId" IS NULL`)
    // The frozen evidence rows (evidence_set_articles) rather than Brief pins,
    // which chapter 04 item 5 dropped: what must outlive the window is whatever a
    // generation cited, because a Brief keeps rendering that run's claims.
    .andWhere(`NOT EXISTS (SELECT 1 FROM evidence_set_articles esa WHERE esa."articleId" = "articles"."id")`)
    .execute();
  return pruned.affected ?? 0;
}
