"""Clerk identity mapping (S01-06, #125).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-07

`users."clerkUserId"` maps a Clerk user to the local row. It is nullable (a user imported or
created before sign-in has none yet) and unique. `users.id` and every owned foreign key stay as
they are. `clerk_pending_deletions` holds a Clerk user whose local account was deleted but whose
Clerk deletion failed, for the reconciliation command in S01-07.

TypeORM never reads either, so Express keeps working on a database that has this revision.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('ALTER TABLE public.users ADD COLUMN "clerkUserId" character varying')
    op.execute('ALTER TABLE public.users ADD CONSTRAINT "UQ_users_clerkUserId" UNIQUE ("clerkUserId")')
    op.execute(
        """
        CREATE TABLE public.clerk_pending_deletions (
            id uuid DEFAULT gen_random_uuid() NOT NULL PRIMARY KEY,
            "clerkUserId" character varying NOT NULL,
            reason text NOT NULL,
            "createdAt" timestamp with time zone DEFAULT now() NOT NULL
        )
        """
    )


def downgrade() -> None:
    raise NotImplementedError("No downgrade; recover from a backup (spec 01).")
