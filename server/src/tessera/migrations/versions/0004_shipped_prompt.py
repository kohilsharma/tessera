"""Clean-bootstrap prompt parity (S01-24, #143; D56). Existing prompt history is unchanged."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Inlined from the reference migration: later prompt changes cannot rewrite this version's parameters.
    op.get_bind().exec_driver_sql('''INSERT INTO prompt_templates (version, params, "isCurrent", "createdAt")
                  SELECT '2026-09-03',
                         '{"tone":"","claimCount":{"min":3,"max":6},"lensEmphasis":"", "surfacedClaimTypes":["consensus","source_specific","contradiction"]}'::jsonb,
                         true, date_trunc('milliseconds', now())
                  WHERE NOT EXISTS (SELECT 1 FROM prompt_templates)''')


def downgrade() -> None:
    raise NotImplementedError("No downgrade; recover from a backup (spec 01).")
