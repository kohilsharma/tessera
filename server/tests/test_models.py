"""The ORM mappings agree with the live schema (the Alembic revisions are the schema writer)."""

from sqlalchemy import create_engine
from sqlalchemy.engine import URL

from tessera.db.mapping_check import assert_mapping_matches_schema
from tessera.db.models import (
    AnalysisClaim, Article, ClaimEvidence, ClerkPendingDeletion, ClusteringRun, EvidenceSet, EntityResolutionRun, EvidenceSetArticle, GenerationRun,
    IngestionConnector, IngestionRun, IntelligenceBrief, PromptTemplate, Publisher, Story, StoryMergeRecord, User,
)


def test_identity_tables_match_the_migrated_schema(migrated_database: URL):
    engine = create_engine(migrated_database)
    with engine.connect() as conn:
        for model in (User, ClerkPendingDeletion):
            assert_mapping_matches_schema(conn, model.__table__)
    engine.dispose()


def test_reader_tables_match_the_migrated_schema(migrated_database: URL):
    # Non-exhaustive: the mappings leave out vector and tsvector columns (and the Brief columns S01-17 maps).
    engine = create_engine(migrated_database)
    with engine.connect() as conn:
        for model in (
            AnalysisClaim, Article, ClaimEvidence, ClusteringRun, EntityResolutionRun, EvidenceSet, EvidenceSetArticle, GenerationRun, IngestionConnector, IngestionRun,
            IntelligenceBrief, PromptTemplate, Publisher, Story, StoryMergeRecord,
        ):
            assert_mapping_matches_schema(conn, model.__table__, exhaustive=False)
    engine.dispose()
