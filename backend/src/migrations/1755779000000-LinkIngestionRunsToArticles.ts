import { MigrationInterface, QueryRunner } from "typeorm";

// Chapter 07 item 4: the linkage a run drill-down needs. `inserted` counted rows
// created and `enriched` counted rows mutated, but nothing connected a run to the
// Articles behind either number — a timestamp window over `discoveredByConnectorId`
// is wrong under concurrent runs and cannot find enriched rows at all, since their
// `createdAt` predates the run.
export class LinkIngestionRunsToArticles1755779000000 implements MigrationInterface {
  name = "LinkIngestionRunsToArticles1755779000000";

  public async up(queryRunner: QueryRunner): Promise<void> {
    // Nullable and deliberately not backfilled: no run record can honestly claim
    // the 40,817 existing rows, so every run before this migration answers
    // "unattributable" on its drill-down. ON DELETE SET NULL mirrors
    // PreserveIngestionRunsOnConnectorDelete's rule one level down: runs outlive
    // their connector, and articles outlive their run.
    await queryRunner.query(`
      ALTER TABLE "articles"
        ADD COLUMN "ingestionRunId" uuid
    `);
    await queryRunner.query(`
      ALTER TABLE "articles"
        ADD CONSTRAINT "FK_articles_ingestion_run_set_null"
        FOREIGN KEY ("ingestionRunId") REFERENCES "ingestion_runs"("id") ON DELETE SET NULL
    `);

    // One row per article an enrichment sighting actually contributed something
    // to — the list an `enriched` count lands on. A plain join table rather than a
    // column: an article is enriched by many runs, and the article's own
    // attribution stays with the run that inserted it.
    await queryRunner.query(`
      CREATE TABLE "ingestion_run_enrichments" (
        "runId" uuid NOT NULL REFERENCES "ingestion_runs"("id") ON DELETE CASCADE,
        "articleId" uuid NOT NULL REFERENCES "articles"("id") ON DELETE CASCADE,
        PRIMARY KEY ("runId", "articleId")
      )
    `);
  }

  public async down(queryRunner: QueryRunner): Promise<void> {
    await queryRunner.query(`DROP TABLE "ingestion_run_enrichments"`);
    await queryRunner.query(`ALTER TABLE "articles" DROP CONSTRAINT "FK_articles_ingestion_run_set_null"`);
    await queryRunner.query(`ALTER TABLE "articles" DROP COLUMN "ingestionRunId"`);
  }
}
