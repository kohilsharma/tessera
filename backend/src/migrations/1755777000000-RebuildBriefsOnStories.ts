import { MigrationInterface, QueryRunner } from "typeorm";

export class RebuildBriefsOnStories1755777000000 implements MigrationInterface {
  name = "RebuildBriefsOnStories1755777000000";

  public async up(queryRunner: QueryRunner): Promise<void> {
    // Chapter 04 item 5: a Brief is one Story plus the generation it froze, and
    // brief_articles contradicted that model — a bag of pinned Articles up to a
    // capacity, which is what let the UI treat a Brief as a basket. The join is
    // dropped and the Brief gains the Story it was always glossed as being built
    // on (CONTEXT.md, ADR-0002 rewritten in the same chapter).
    //
    // Existing rows are deleted first, by decision rather than migrated: they are
    // demo rows built the old way, and inferring a Story from a bag of pinned
    // Articles is lossy and can pick wrong. Anyone holding a Brief they care
    // about migrates that one by hand before running this.
    await queryRunner.query(`DELETE FROM "intelligence_briefs"`);

    // NOT NULL is safe because the table is now empty. ON DELETE CASCADE matches
    // every other stories reference: a Story that no longer exists (an Admin
    // merged it away) is not something a Brief can keep meaning.
    await queryRunner.query(`
      ALTER TABLE "intelligence_briefs"
        ADD COLUMN "storyId" uuid NOT NULL REFERENCES "stories" ("id") ON DELETE CASCADE
    `);

    await queryRunner.query(`DROP TABLE "brief_articles"`);
  }

  public async down(queryRunner: QueryRunner): Promise<void> {
    // The old shape, for a rollback only: the deleted rows cannot be brought
    // back, and a down-migrated Brief has no Articles pinned.
    await queryRunner.query(`
      CREATE TABLE "brief_articles" (
        "briefId" uuid NOT NULL REFERENCES "intelligence_briefs" ("id") ON DELETE CASCADE,
        "articleId" uuid NOT NULL REFERENCES "articles" ("id") ON DELETE CASCADE,
        "createdAt" timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY ("briefId", "articleId")
      )
    `);
    await queryRunner.query(`ALTER TABLE "intelligence_briefs" DROP COLUMN "storyId"`);
  }
}
