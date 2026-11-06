# server/

Target backend (ADR-0041): FastAPI, SQLAlchemy, Alembic, Celery. Stage 01 builds it beside the
reference in `backend/`. So far: the database layer (S01-02, #121) and the app foundation with `GET /api/v1/health`
(S01-03, #122).

Python 3.13, managed with `uv`. Dependencies are pinned in `pyproject.toml` and `uv.lock`.

## Tests

```bash
cd server && uv run pytest
```

Needs Docker: tests start `pgvector/pgvector:pg16` and `redis:7-alpine` with testcontainers. `tests/conftest.py` gives
later tickets `migrated_database` (a fresh database at Alembic head, cloned from a template migrated
once per session) and `tessera.db.mapping_check.assert_mapping_matches_schema`, which a SQLAlchemy
mapping test calls to prove its columns and types agree with the live schema.

## Running the API

```bash
cd server
DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_clone \
REDIS_URL=redis://localhost:6380/2 \
uv run uvicorn tessera.app:create_app --factory --port 8000
curl -i localhost:8000/api/v1/health
```

Point it at an adopted clone (see below), never at the reference database `tessera`: the app refuses that
name, like the Alembic commands. Settings come from the environment (or a `server/.env`), under the names in
`backend/.env.example` where the meaning matches: `DATABASE_URL`, `REDIS_URL`, `LOG_LEVEL`,
`AUTH_RATE_LIMIT_WINDOW_MS` / `_MAX` (60000 / 30) and `GENERATION_RATE_LIMIT_WINDOW_MS` / `_MAX`
(60000 / 10). `REDIS_URL` is required: the rate limits count in Redis. Invalid limit values fall back to
the reference defaults. Auth and generation share the reference's Redis bucket per client address.
uvicorn trusts `X-Forwarded-For` from 127.0.0.1 by default, so behind the Next rewrite the limiter keys on
the browser address, where Express keys on the socket address (Next itself). Keep that default.

Conventions every route follows (they are what the Express reference does):

- Return `tessera.lib.encoding.JSONResponse`, not a bare dict. FastAPI's own encoder prints a datetime
  with microseconds before ours runs. Ours prints `Date.toISOString()` form (UTC, three digits,
  truncated, `Z`) and numbers as JavaScript does (`1`, not `1.0`).
- Raise `tessera.lib.errors.ApiError(status, message, error_code=None)` for a 4xx. Do not raise
  `HTTPException`: a 404 or 405 from it is read as "no such route" and answers with Express's HTML page.
- A validation failure is 422 `{"error": "<message>"}`. Use `ApiError(422, "<the reference's text>")`
  where the frontend shows the message; the default message is the first Pydantic error.
- Sessions come from `tessera.db.session.get_session`.
- Use `APIRouter(prefix="/api/v1", route_class=tessera.lib.routing.ExpressRoute)` for route families.
  It preserves case-insensitive paths and HEAD on GET routes without changing captured identifier case.
  The shared JSON response adds Express-style weak ETags and honors conditional GETs. Request context
  parses JSON before the limiter and router, so malformed JSON returns the reference's sanitized 500.

## Parity harness

`cd server && uv run pytest -m parity` compares FastAPI with the Express reference on two clones of a
restored template. It needs Node, the Compose Postgres and Redis, and a template made with
`scripts/restore-verify.sh template`. Its usage and the case-file format are in
`docs/verification/stage-01/parity-harness.md` (local, gitignored) and in `parity/cases.py`. A plain
`uv run pytest` does not run it.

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
