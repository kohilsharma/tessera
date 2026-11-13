"""Durable worker delivery receipts (S01-23, #142); domain run history stays unchanged."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE TABLE public.job_deliveries ("taskId" text PRIMARY KEY, subject text NOT NULL, '
               "status text NOT NULL CHECK (status IN ('queued', 'running', 'unknown', 'completed', 'failed')), "
               '"startedAt" timestamptz NOT NULL, "completedAt" timestamptz)')
    op.execute("CREATE INDEX job_deliveries_unresolved ON public.job_deliveries (subject) WHERE status IN ('queued', 'running', 'unknown')")


def downgrade() -> None:
    raise NotImplementedError("No downgrade; recover from a backup (spec 01).")
