# server/

Target backend (ADR-0041): FastAPI, SQLAlchemy, Alembic, Celery. Stage 01 builds it beside the
reference in `backend/`. Only the database layer exists so far (S01-02, #121).

Python 3.13, managed with `uv`. Dependencies are pinned in `pyproject.toml` and `uv.lock`.

## Tests

```bash
cd server && uv run pytest
```

Needs Docker: tests start `pgvector/pgvector:pg16` with testcontainers. `tests/conftest.py` gives
later tickets `migrated_database` (a fresh database at Alembic head, cloned from a template migrated
once per session) and `tessera.db.mapping_check.assert_mapping_matches_schema`, which a SQLAlchemy
mapping test calls to prove its columns and types agree with the live schema.

## One schema writer

Alembic is the only schema writer for a database this stack owns. `0001` is the baseline: the end
state of the 39 TypeORM migrations (terminal: `LinkIngestionRunsToArticles1755779000000`), taken
from `pg_dump --schema-only` of a restored clone and reviewed by hand. It has no downgrade.

**TypeORM migrations must not run against an Alembic-stamped database**, and Alembic refuses a
database whose TypeORM ledger is past the terminal migration. Never use `synchronize` or ORM
metadata to create tables.

`DATABASE_URL` selects the database (`postgres://` or `postgresql://`; psycopg 3 is forced).
An explicit database name is required; driver defaults to the username or environment are refused.
A database named `tessera` is refused unless `TESSERA_ALLOW_REFERENCE=1`, which only the
founder-run switch (S01-27) sets.
Connection-routing query parameters (`dbname`, `host`, `hostaddr`, `port`, `service`, `conninfo`)
are refused; put the host, port and database in the URL itself.

### New database

```bash
cd server && DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_dev uv run alembic upgrade head
```

Creates the `pg_trgm`, `uuid-ossp` and `vector` extensions and the whole schema, then records `0001`.
It refuses a database that already has the tables but no `alembic_version`.

### Existing database (a restored clone)

```bash
cd server && DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_clone uv run tessera-db adopt
```

Checks that the clone's TypeORM ledger ends at the terminal migration, then that its schema equals
`src/tessera/db/baseline.schema.txt`, using the same query as `scripts/restore-verify.sh schema`.
The check and stamp share one database connection and transaction; `PG_CONTAINER` does not select
the adoption target. On a difference it prints a unified diff and stops.
Stage 01 adoption still requires a local database URL. Stop other schema writers first: sharing
a transaction does not lock out concurrent DDL.
On a match it runs `alembic stamp 0001`. Stamping creates only the `alembic_version` table; no
application table is touched, and TypeORM's `migrations` table stays as history.
The founder approved this metadata-table exception to issue #121's zero-DDL criterion on 2026-11-05.
