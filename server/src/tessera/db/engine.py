"""Database URL handling shared by Alembic, the adoption command and (later) the app."""

import os

from sqlalchemy.engine import URL, make_url


def to_sqlalchemy_url(url: str | URL) -> URL:
    """Force the psycopg 3 driver; the Node side writes plain postgres:// URLs."""
    parsed = make_url(url)
    if parsed.drivername in ("postgres", "postgresql"):
        parsed = parsed.set(drivername="postgresql+psycopg")
    return parsed


def database_url() -> URL:
    raw = os.environ.get("DATABASE_URL")
    if not raw:
        raise RuntimeError("DATABASE_URL is not set")
    return to_sqlalchemy_url(raw)
