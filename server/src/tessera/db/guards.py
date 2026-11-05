"""Refusals that keep one schema writer per database (epic #119, "Data safety")."""

import os

from sqlalchemy import Connection, text
from sqlalchemy.engine import URL

# The last TypeORM migration in backend/src/migrations, ledger id 39 of 39.
TYPEORM_TERMINAL_TIMESTAMP = 1755779000000
TYPEORM_TERMINAL_NAME = "LinkIngestionRunsToArticles1755779000000"

# The founder's working database. Only the founder-run switch ticket (S01-27) may change it.
REFERENCE_DATABASE = "tessera"
ALLOW_REFERENCE_ENV = "TESSERA_ALLOW_REFERENCE"


def table_exists(conn: Connection, name: str) -> bool:
    return conn.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{name}"}).scalar_one()


class Refused(RuntimeError):
    """A guard stopped the run. The message says why and what to do instead."""


def refuse_reference_database(url: URL) -> None:
    if not url.database:
        raise Refused("DATABASE_URL must contain an explicit database name; driver defaults are not allowed.")
    overrides = set(url.query) & {"dbname", "host", "hostaddr", "port", "service", "conninfo"}
    if overrides:
        raise Refused(
            f"connection-routing query parameters are not allowed: {', '.join(sorted(overrides))}. "
            "Set the host, port and database in DATABASE_URL itself."
        )
    if url.database == REFERENCE_DATABASE and os.environ.get(ALLOW_REFERENCE_ENV) != "1":
        raise Refused(
            f"refusing to touch the database named '{REFERENCE_DATABASE}': it is the reference. "
            f"Work on a restored clone (scripts/restore-verify.sh clone). "
            f"Set {ALLOW_REFERENCE_ENV}=1 only in the founder-run switch (S01-27)."
        )


def typeorm_ledger_max(conn: Connection) -> int | None:
    """Highest timestamp in TypeORM's `migrations` ledger, or None when there is no ledger."""
    if not table_exists(conn, "migrations"):
        return None
    return conn.execute(text("SELECT max(timestamp) FROM public.migrations")).scalar_one()


def refuse_if_typeorm_ahead(conn: Connection) -> None:
    """Two-runner guard: TypeORM must not have moved past the baseline's terminal migration."""
    newest = typeorm_ledger_max(conn)
    if newest is not None and newest > TYPEORM_TERMINAL_TIMESTAMP:
        raise Refused(
            f"the TypeORM ledger holds migration {newest}, past the baseline's terminal "
            f"{TYPEORM_TERMINAL_NAME}. This database is still advanced by TypeORM; "
            "Alembic must not touch it."
        )
