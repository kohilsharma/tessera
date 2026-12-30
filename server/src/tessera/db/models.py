"""SQLAlchemy mappings. Alembic owns the schema; these never create tables (see `mapping_check`)."""

import uuid
from datetime import datetime

from typing import Any

from sqlalchemy import ARRAY, Boolean, DateTime, Double, ForeignKey, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# Not a bcrypt hash, so no password can match it; Clerk holds the credential. The column is NOT NULL.
NO_PASSWORD = "!clerk"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    email: Mapped[str] = mapped_column(String, unique=True)
    passwordHash: Mapped[str] = mapped_column(String)
    role: Mapped[str] = mapped_column(String)
    colorMode: Mapped[str] = mapped_column(String, server_default="system")
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    clerkUserId: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)


class ClerkPendingDeletion(Base):
    __tablename__ = "clerk_pending_deletions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    clerkUserId: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(Text)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


# The reader tables below omit the `vector` and `tsvector` columns (embedding, searchVector): nothing here
# reads them, and the tests check these mappings non-exhaustively. Attribute order is the reference
# entity's property order, which is the key order Express serializes.


class ClusteringRun(Base):
    __tablename__ = "clustering_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    status: Mapped[str] = mapped_column(String)
    startedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completedAt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    embedded: Mapped[int] = mapped_column(Integer, server_default="0")
    considered: Mapped[int] = mapped_column(Integer, server_default="0")
    assigned: Mapped[int] = mapped_column(Integer, server_default="0")
    heldForReview: Mapped[int] = mapped_column(Integer, server_default="0")
    seeded: Mapped[int] = mapped_column(Integer, server_default="0")
    unclustered: Mapped[int] = mapped_column(Integer, server_default="0")
    storiesCreated: Mapped[int] = mapped_column(Integer, server_default="0")
    errorSummary: Mapped[str | None] = mapped_column(Text, nullable=True)


class Publisher(Base):
    __tablename__ = "publishers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    name: Mapped[str] = mapped_column(String)
    domain: Mapped[str] = mapped_column(String, unique=True)
    termsClass: Mapped[str] = mapped_column(String, server_default="licensed")
    leaning: Mapped[str | None] = mapped_column(String, nullable=True)
    leaningSource: Mapped[str | None] = mapped_column(String, nullable=True)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class Story(Base):
    __tablename__ = "stories"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    slug: Mapped[str] = mapped_column(String, unique=True)
    title: Mapped[str] = mapped_column(String)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String)
    firstSeenAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lastSeenAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lastUpdatedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    clusteringRunId: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clustering_runs.id"), nullable=True)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    threadId: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)  # Stories that share one are a Thread (0006)
    shortHeadline: Mapped[str | None] = mapped_column(String, nullable=True)


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    storyId: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stories.id"), nullable=True)
    storyAssignmentStatus: Mapped[str | None] = mapped_column(String, nullable=True)
    storyAssignmentScore: Mapped[float | None] = mapped_column(Double, nullable=True)
    publisherId: Mapped[uuid.UUID] = mapped_column(ForeignKey("publishers.id"))
    title: Mapped[str] = mapped_column(String)
    url: Mapped[str] = mapped_column(String, unique=True)
    analysisText: Mapped[str | None] = mapped_column(Text, nullable=True)
    analysisTextMode: Mapped[str] = mapped_column(String)
    tone: Mapped[float | None] = mapped_column(Double, nullable=True)
    publishedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    extractionAttemptedAt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    discoveredByConnectorId: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    ingestionRunId: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class GenerationRun(Base):
    __tablename__ = "generation_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    storyId: Mapped[uuid.UUID] = mapped_column(ForeignKey("stories.id"))
    evidenceSetId: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    lens: Mapped[str] = mapped_column(String)
    promptVersion: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String)
    model: Mapped[str] = mapped_column(String)
    triggeredByUserId: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    rawResponse: Mapped[str | None] = mapped_column(Text, nullable=True)
    validationResult: Mapped[Any] = mapped_column(JSONB, nullable=True)
    failureCode: Mapped[str | None] = mapped_column(String, nullable=True)
    failureMessage: Mapped[str | None] = mapped_column(Text, nullable=True)
    startedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EvidenceSet(Base):
    __tablename__ = "evidence_sets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    storyId: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stories.id"), nullable=True)
    contentHash: Mapped[str] = mapped_column(String)
    articleCount: Mapped[int] = mapped_column(Integer)
    distinctPublisherCount: Mapped[int] = mapped_column(Integer)
    dataMode: Mapped[str | None] = mapped_column(String, nullable=True)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class EvidenceSetArticle(Base):
    """One frozen row of an EvidenceSet. The `*Snapshot` columns are null together or set together."""

    __tablename__ = "evidence_set_articles"

    evidenceSetId: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence_sets.id"), primary_key=True)
    articleId: Mapped[uuid.UUID] = mapped_column(ForeignKey("articles.id"), primary_key=True)
    evidenceId: Mapped[str] = mapped_column(String)
    articleContentHash: Mapped[str] = mapped_column(String)
    sourceRank: Mapped[int] = mapped_column(Integer)
    selectionReason: Mapped[str] = mapped_column(String)
    includedExcerptSnapshot: Mapped[str] = mapped_column(Text)
    titleSnapshot: Mapped[str | None] = mapped_column(String, nullable=True)
    urlSnapshot: Mapped[str | None] = mapped_column(String, nullable=True)
    publishedAtSnapshot: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    analysisTextModeSnapshot: Mapped[str | None] = mapped_column(String, nullable=True)
    publisherIdSnapshot: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    publisherNameSnapshot: Mapped[str | None] = mapped_column(String, nullable=True)
    publisherDomainSnapshot: Mapped[str | None] = mapped_column(String, nullable=True)


class AnalysisClaim(Base):
    __tablename__ = "analysis_claims"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    generationRunId: Mapped[uuid.UUID] = mapped_column(ForeignKey("generation_runs.id"))
    claimType: Mapped[str] = mapped_column(String)
    text: Mapped[str] = mapped_column(Text)  # shadows sqlalchemy.text inside this class body, hence func.now() below
    displayOrder: Mapped[int] = mapped_column(Integer)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ClaimEvidence(Base):
    __tablename__ = "claim_evidence"

    claimId: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_claims.id"), primary_key=True)
    evidenceId: Mapped[str] = mapped_column(String, primary_key=True)
    articleId: Mapped[uuid.UUID] = mapped_column(ForeignKey("articles.id"))
    relationship: Mapped[str | None] = mapped_column(String, nullable=True)


class StoryMergeRecord(Base):
    __tablename__ = "story_merge_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    survivorStoryId: Mapped[uuid.UUID] = mapped_column(ForeignKey("stories.id"))
    mergedStoryId: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    mergedStory: Mapped[Any] = mapped_column(JSONB)
    articles: Mapped[Any] = mapped_column(JSONB)
    rejectedAssignments: Mapped[Any] = mapped_column(JSONB)
    evidenceSetIds: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}")
    generationRunIds: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), server_default="{}")
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class IntelligenceBrief(Base):
    __tablename__ = "intelligence_briefs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    title: Mapped[str] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String)
    articleCapacityLimit: Mapped[int] = mapped_column(Integer, server_default="20")
    coverImageKey: Mapped[str | None] = mapped_column(String, nullable=True)
    ownerId: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    updatedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    generationRunId: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("generation_runs.id"), nullable=True)
    storyId: Mapped[uuid.UUID] = mapped_column(ForeignKey("stories.id"))


class IngestionConnector(Base):
    __tablename__ = "ingestion_connectors"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    name: Mapped[str] = mapped_column(String, unique=True)
    kind: Mapped[str] = mapped_column(String)
    endpoint: Mapped[str] = mapped_column(String)
    feedProvidesFullText: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    connectorId: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    connectorName: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String)
    startedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completedAt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    discovered: Mapped[int] = mapped_column(Integer, server_default="0")
    inserted: Mapped[int] = mapped_column(Integer, server_default="0")
    enriched: Mapped[int] = mapped_column(Integer, server_default="0")
    duplicate: Mapped[int] = mapped_column(Integer, server_default="0")
    rejectedByPolicy: Mapped[int] = mapped_column(Integer, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, server_default="0")
    errorSummary: Mapped[str | None] = mapped_column(Text, nullable=True)
    cursor: Mapped[str | None] = mapped_column(String, nullable=True)


class EntityResolutionRun(Base):
    __tablename__ = "entity_resolution_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    status: Mapped[str] = mapped_column(String)
    startedAt: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completedAt: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    annotationsRead: Mapped[int] = mapped_column(Integer, server_default="0")
    articlesRead: Mapped[int] = mapped_column(Integer, server_default="0")
    considered: Mapped[int] = mapped_column(Integer, server_default="0")
    promoted: Mapped[int] = mapped_column(Integer, server_default="0")
    belowFloor: Mapped[int] = mapped_column(Integer, server_default="0")
    demoted: Mapped[int] = mapped_column(Integer, server_default="0")
    edgesBuilt: Mapped[int] = mapped_column(Integer, server_default="0")
    merged: Mapped[int] = mapped_column(Integer, server_default="0")
    proposed: Mapped[int] = mapped_column(Integer, server_default="0")
    errorSummary: Mapped[str | None] = mapped_column(Text, nullable=True)


class PromptTemplate(Base):
    __tablename__ = "prompt_templates"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    version: Mapped[str] = mapped_column(String)
    params: Mapped[Any] = mapped_column(JSONB)
    isCurrent: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    createdByUserId: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    ownerId: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String)
    value: Mapped[str] = mapped_column(String)
    createdAt: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
