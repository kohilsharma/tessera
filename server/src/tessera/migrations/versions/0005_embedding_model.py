"""Record which embedding model made each stored vector (PV-05, ADR-0040): `articles` and `stories` gain a nullable `embeddingModel`.

Every vector that exists now predates versioning, so its model is unknown: `legacy`, which `tessera re-embed` always replaces.
Additive and nullable, so the previous release still reads this schema (ADR-0044).
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    for table in ("articles", "stories"):
        conn.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "embeddingModel" varchar(200)')
        conn.exec_driver_sql(f'UPDATE "{table}" SET "embeddingModel" = \'legacy\' WHERE "embedding" IS NOT NULL')


def downgrade() -> None:
    raise NotImplementedError("No downgrade; recover from a backup (spec 01).")
