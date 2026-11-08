"""SQLAlchemy mappings. Alembic owns the schema; these never create tables (see `mapping_check`)."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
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
