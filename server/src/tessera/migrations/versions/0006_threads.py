"""Threads, short headlines and Grave marks (S05-02, #275; ADR-0047).

A Thread is the Stories that share a `threadId`; it has no row of its own, so one that loses its Stories is gone by itself. A `threadId` no
other Story has is not a Thread to anybody: it stays so that an unmerge can bring the others back. `threadAskedAt` is when the Story was
answered about or an Admin removed it, and NULL while it may still be asked. `grave` is NULL until a model answered, and reads as Grave.
All nullable, so the previous release still runs on this schema (ADR-0044).
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('ALTER TABLE "stories" ADD COLUMN "threadId" uuid, ADD COLUMN "threadAskedAt" timestamptz, '
               'ADD COLUMN "shortHeadline" varchar, ADD COLUMN "grave" boolean')
    op.execute('CREATE INDEX "IDX_stories_threadId" ON "stories" ("threadId") WHERE "threadId" IS NOT NULL')
    op.execute('ALTER TABLE "story_merge_records" ADD COLUMN "survivorThread" jsonb')


def downgrade() -> None:
    raise NotImplementedError("No downgrade; recover from a backup (spec 01).")
