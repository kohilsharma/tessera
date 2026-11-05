"""Adopt a database TypeORM built: check its schema equals the baseline, then stamp.

The comparison uses S01-01's tool (scripts/restore-verify.sh schema), which reads the
catalog through `docker exec` on the Compose Postgres container (or PG_CONTAINER). The
database in DATABASE_URL must live in that container.
"""

import difflib
import os
import subprocess
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import URL

from tessera.db.guards import (
    TYPEORM_TERMINAL_NAME,
    TYPEORM_TERMINAL_TIMESTAMP,
    Refused,
    refuse_reference_database,
    typeorm_ledger_max,
)

BASELINE_REVISION = "0001"
SERVER_DIR = Path(__file__).resolve().parents[3]
REPO_DIR = SERVER_DIR.parent
BASELINE_SCHEMA = Path(__file__).with_name("baseline.schema.txt")
# Tables whose presence is not part of the application schema.
LEDGER_TABLES = ("migrations", "alembic_version")


def alembic_config(url: URL) -> Config:
    config = Config(str(SERVER_DIR / "alembic.ini"))
    config.attributes["url"] = url.render_as_string(hide_password=False)
    return config


def live_schema(database: str) -> str:
    cmd = [str(REPO_DIR / "scripts" / "restore-verify.sh"), "schema", database]
    for table in LEDGER_TABLES:
        cmd += ["--exclude-table", table]
    done = subprocess.run(cmd, capture_output=True, text=True, env=os.environ)
    if done.returncode != 0:
        raise Refused(f"could not read the schema of {database}: {done.stderr.strip()}")
    return done.stdout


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
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        newest = typeorm_ledger_max(conn)
        if conn.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL")).scalar_one():
            raise Refused("this database already has an alembic_version table; nothing to adopt.")
    if newest != TYPEORM_TERMINAL_TIMESTAMP:
        raise Refused(
            f"expected a TypeORM ledger ending at {TYPEORM_TERMINAL_NAME}, found "
            f"{newest if newest is not None else 'no ledger'}. A new database is built "
            "with 'alembic upgrade head', not adopted."
        )
    diff = schema_diff(BASELINE_SCHEMA.read_text(), live_schema(url.database))
    if diff:
        raise Refused("the schema differs from the baseline:\n" + diff)
    command.stamp(alembic_config(url), BASELINE_REVISION)
