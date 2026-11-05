"""Adopt a database TypeORM built: check its schema equals the baseline, then stamp.

The comparison uses S01-01's shared fingerprint query on the same connection and
transaction as the stamp. Stop other schema writers before adoption.
"""

import difflib
from pathlib import Path

from alembic import command
from sqlalchemy import Connection, create_engine, pool, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

from tessera.db.engine import SERVER_DIR, alembic_config
from tessera.db.guards import (
    TYPEORM_TERMINAL_NAME,
    TYPEORM_TERMINAL_TIMESTAMP,
    Refused,
    refuse_reference_database,
    table_exists,
    typeorm_ledger_max,
)

BASELINE_REVISION = "0001"
REPO_DIR = SERVER_DIR.parent
BASELINE_SCHEMA = Path(__file__).with_name("baseline.schema.txt")
# Tables whose presence is not part of the application schema.
LEDGER_TABLES = ("migrations", "alembic_version")


def live_schema(conn: Connection) -> str:
    try:
        conn.exec_driver_sql(
            "SET LOCAL TimeZone='UTC'; SET LOCAL extra_float_digits=3; SET LOCAL DateStyle='ISO, MDY'; "
            "SET LOCAL IntervalStyle='postgres'; SET LOCAL bytea_output='hex'; SET LOCAL lc_messages='C'; "
            "SET LOCAL search_path=public;"
        )
        query = (REPO_DIR / "scripts" / "schema-fingerprint.sql").read_text().replace(
            ":'excl'::text[]", "CAST(:excluded AS text[])"
        )
        lines = conn.execute(text(query), {"excluded": list(LEDGER_TABLES)}).scalars()
        return "".join(line + "\n" for line in lines)
    except (OSError, SQLAlchemyError) as error:
        raise Refused(f"could not read the schema of {conn.engine.url.database}: {error}") from error


def schema_diff(expected: str, actual: str) -> str:
    return "".join(
        difflib.unified_diff(
            expected.splitlines(keepends=True),
            actual.splitlines(keepends=True),
            fromfile="baseline",
            tofile="database",
        )
    )


def adopt(url: URL) -> None:
    refuse_reference_database(url)
    if url.host not in (None, "", "localhost", "127.0.0.1", "::1"):
        raise Refused("stage 01 adoption requires DATABASE_URL to name a local database.")
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.begin() as conn:
        newest = typeorm_ledger_max(conn)
        if table_exists(conn, "alembic_version"):
            raise Refused("this database already has an alembic_version table; nothing to adopt.")
        if newest != TYPEORM_TERMINAL_TIMESTAMP:
            raise Refused(
                f"expected a TypeORM ledger ending at {TYPEORM_TERMINAL_NAME}, found "
                f"{newest if newest is not None else 'no ledger'}. A new database is built "
                "with 'alembic upgrade head', not adopted."
            )
        diff = schema_diff(BASELINE_SCHEMA.read_text(), live_schema(conn))
        if diff:
            raise Refused("the schema differs from the baseline:\n" + diff)
        config = alembic_config(url)
        config.attributes["connection"] = conn
        command.stamp(config, BASELINE_REVISION)
