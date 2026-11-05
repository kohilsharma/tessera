"""Adopt a database TypeORM built: check its schema equals the baseline, then stamp.

The comparison uses S01-01's tool (scripts/restore-verify.sh schema), which reads the
catalog through `docker exec` on the Compose Postgres container (or PG_CONTAINER). The
database in DATABASE_URL must live in that container, so a non-local host is refused.
The checks and the stamp are separate steps, not one locked transaction.
"""

import difflib
import subprocess
from pathlib import Path

from alembic import command
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL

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


def live_schema(database: str) -> str:
    cmd = [str(REPO_DIR / "scripts" / "restore-verify.sh"), "schema", database]
    for table in LEDGER_TABLES:
        cmd += ["--exclude-table", table]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"could not run the schema check for {database}: {error}") from error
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
    # The tool reads the database by name inside the local container; the stamp uses the URL.
    # Only a local URL can be sure to be the same server.
    if not url.database or url.host not in (None, "", "localhost", "127.0.0.1", "::1"):
        raise Refused("the schema check reads the local Compose container: DATABASE_URL must name a local database.")
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        newest = typeorm_ledger_max(conn)
        if table_exists(conn, "alembic_version"):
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
