import { MigrationInterface, QueryRunner } from "typeorm";

export class AddStoryLastUpdatedAt1755776000000 implements MigrationInterface {
  name = "AddStoryLastUpdatedAt1755776000000";

  public async up(queryRunner: QueryRunner): Promise<void> {
    // A real update clock, distinct from lastSeenAt (a max over member *publish*
    // dates): lastUpdatedAt records when the Story's membership last changed, so
    // "what is new" is answerable. Written only where an assignment transitions
    // to accepted, plus the merge survivor — never by a pending assignment, a
    // rejection, or a generation.
    await queryRunner.query(`ALTER TABLE "stories" ADD COLUMN "lastUpdatedAt" timestamptz`);
    // Existing rows take createdAt: the moment the row appeared. Not lastSeenAt —
    // backfilling from it would assert an update that never happened.
    await queryRunner.query(`UPDATE "stories" SET "lastUpdatedAt" = "createdAt"`);
    await queryRunner.query(`ALTER TABLE "stories" ALTER COLUMN "lastUpdatedAt" SET NOT NULL`);
    await queryRunner.query(`ALTER TABLE "stories" ALTER COLUMN "lastUpdatedAt" SET DEFAULT now()`);
  }

  public async down(queryRunner: QueryRunner): Promise<void> {
    await queryRunner.query(`ALTER TABLE "stories" ALTER COLUMN "lastUpdatedAt" DROP DEFAULT`);
    await queryRunner.query(`ALTER TABLE "stories" ALTER COLUMN "lastUpdatedAt" DROP NOT NULL`);
    await queryRunner.query(`ALTER TABLE "stories" DROP COLUMN "lastUpdatedAt"`);
  }
}
