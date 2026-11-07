"""The ORM mappings agree with the live schema (the Alembic revisions are the schema writer)."""

from sqlalchemy import create_engine
from sqlalchemy.engine import URL

from tessera.db.mapping_check import assert_mapping_matches_schema
from tessera.db.models import ClerkPendingDeletion, User


def test_identity_tables_match_the_migrated_schema(migrated_database: URL):
    engine = create_engine(migrated_database)
    with engine.connect() as conn:
        for model in (User, ClerkPendingDeletion):
            assert_mapping_matches_schema(conn, model.__table__)
    engine.dispose()
