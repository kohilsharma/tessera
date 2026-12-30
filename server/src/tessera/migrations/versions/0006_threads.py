"""Threads, short headlines and Grave marks (S05-02, #275; ADR-0047).

A Thread is the Stories that share a `threadId`; it has no row of its own, so one that loses its Stories is gone by itself. A `threadId` no
other Story has is not a Thread to anybody: it stays so that an unmerge can bring the others back. `threadAskedAt` is when the Story was
answered about, `threadRemovedAt` when an Admin took it out for good. `grave` is NULL until a model answered, and reads as Grave.
All nullable, so the previous release still runs on this schema (ADR-0044). IF NOT EXISTS because going back to v0.1.9 means stamping the
database 0005 with these columns in it (infra/preview/README.md), and the next release runs this again.
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('ALTER TABLE "stories" ADD COLUMN IF NOT EXISTS "threadId" uuid, ADD COLUMN IF NOT EXISTS "threadAskedAt" timestamptz, '
               'ADD COLUMN IF NOT EXISTS "threadRemovedAt" timestamptz, ADD COLUMN IF NOT EXISTS "shortHeadline" varchar, ADD COLUMN IF NOT EXISTS "grave" boolean')
    op.execute('CREATE INDEX IF NOT EXISTS "IDX_stories_threadId" ON "stories" ("threadId") WHERE "threadId" IS NOT NULL')
    op.execute('ALTER TABLE "story_merge_records" ADD COLUMN IF NOT EXISTS "survivorThread" jsonb')


def downgrade() -> None:
    raise NotImplementedError("No downgrade; recover from a backup (spec 01).")
