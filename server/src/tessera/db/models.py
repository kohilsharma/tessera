"""SQLAlchemy mappings. Alembic owns the schema; these never create tables (see `mapping_check`)."""

import uuid
from datetime import datetime

from typing import Any

from sqlalchemy import ARRAY, Boolean, DateTime, Double, ForeignKey, Integer, String, Text, text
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
    ownerId: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
