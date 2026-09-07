import { MigrationInterface, QueryRunner } from "typeorm";

export class RecordMergedBriefs1755778000000 implements MigrationInterface {
  name = "RecordMergedBriefs1755778000000";

  public async up(queryRunner: QueryRunner): Promise<void> {
    // Chapter 04 item 5 follow-on: a Brief now carries a storyId, and a merge
    // repoints those rows to the survivor rather than letting the emptied
    // Story's ON DELETE CASCADE take a reader's Brief with it. This column is
    // what makes an unmerge able to put them back — without it, a merge undone
    // would leave the Brief on the survivor while its frozen generation
    // returned to the restored Story, breaking the "a Brief freezes its own
    // Story's analysis" rule in data.
    await queryRunner.query(`
      ALTER TABLE "story_merge_records"
        ADD COLUMN "briefIds" uuid[] NOT NULL DEFAULT '{}'
    `);
  }

  public async down(queryRunner: QueryRunner): Promise<void> {
    await queryRunner.query(`ALTER TABLE "story_merge_records" DROP COLUMN "briefIds"`);
  }
}
