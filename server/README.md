# server/

The backend (ADR-0041): FastAPI, SQLAlchemy, Alembic, Celery. It replaced the Express/TypeORM/BullMQ reference
that stage 01 migrated from; that reference was removed in S01-28 (#147), and its last commit is `43ce581`. Comments here
and in the source that cite `backend/src/...`, `backend/.env.example`, `tests/ts/...` or `parity/...` (the Express/FastAPI harness) name files at that commit (`git show 43ce581:<path>`).

Python 3.13, managed with `uv`. Dependencies are pinned in `pyproject.toml` and `uv.lock`.

## Tests

```bash
cd server && uv run pytest
```

Needs Docker: tests start `pgvector/pgvector:0.8.6-pg16` (pinned: the baseline schema records the extension version) and `redis:7-alpine` with testcontainers. `tests/conftest.py` gives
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
`.env.example` where the meaning matches: `DATABASE_URL`, `REDIS_URL`, `LOG_LEVEL`,
`AUTH_RATE_LIMIT_WINDOW_MS` / `_MAX` (60000 / 30) and `GENERATION_RATE_LIMIT_WINDOW_MS` / `_MAX`
(60000 / 10). `REDIS_URL` is required: the rate limits count in Redis. Invalid limit values fall back to
the reference defaults. `HEARTBEAT_URL` is the Healthchecks.io ping URL; empty disables it. Auth and
generation share the reference's Redis bucket per client address.
`SENTRY_DSN` sends unhandled API and worker errors to Sentry, without user data; empty (the default) sends nothing.
`SENTRY_ENVIRONMENT` names the environment on each Sentry event (default `development`).
uvicorn trusts `X-Forwarded-For` from 127.0.0.1 by default, so behind the Next rewrite the limiter keys on
the browser address, where Express keys on the socket address (Next itself). Keep that default.

Run one uvicorn worker. Story generation dedupes identical in-flight requests with a per-process map
(`generation/run.py`, `shortcut:`), so two workers could each start a run for the same key. Upgrade to a
Postgres advisory lock before running more than one.

Graph settings use the same environment/dotenv source: `GRAPH_ENTITY_PROMOTION_FLOOR` (5, range 1-1000),
`GRAPH_VIEW_NODES` (50, 1-200), `GRAPH_VIEW_EDGES_PER_ENTITY` (6, 1-100),
`GRAPH_VIEW_THEME_FACETS` (12, 1-100), and `GRAPH_VIEW_EDGE_CITATIONS` (20, 1-200).
Blank values use the defaults; invalid values refuse app startup, as in the reference.

`RETENTION_WINDOW_DAYS` (7, range 1-365) sets how long the GDELT firehose is kept and the window the
graph reports. `uv run tessera prune` applies it once without opening a Redis connection, a worker or a
connector run. While a graph pass runs it prunes nothing and exits 1.

Conventions every route follows (they are what the Express reference does):

- Return `tessera.lib.encoding.JSONResponse`, not a bare dict. FastAPI's own encoder prints a datetime
  with microseconds before ours runs. Ours prints `Date.toISOString()` form (UTC, three digits,
  truncated, `Z`) and numbers as JavaScript does (`1`, not `1.0`).
- Raise `tessera.lib.errors.ApiError(status, message, error_code=None)` for a 4xx. Do not raise
  `HTTPException`: a 404 or 405 from it is read as "no such route" and answers `404 {"error": "Not found"}`.
- A validation failure is 422 `{"error": "<message>"}`. Use `ApiError(422, "<the reference's text>")`
  where the frontend shows the message; the default message is the first Pydantic error.
- Sessions come from `tessera.db.session.get_session`.
- Use `APIRouter(prefix="/api/v1", route_class=tessera.lib.routing.ExpressRoute)` for route families.
  It preserves case-insensitive paths and HEAD on GET routes without changing captured identifier case.
  The shared JSON response adds Express-style weak ETags and honors conditional GETs. Request context
  parses JSON before the limiter and router, so malformed JSON returns the reference's sanitized 500.

## Recorded reference values

Tests that port a reference behavior read expected values from `tests/fixtures/ts_*.json`. They were recorded by running the
Node reference's own code (generators in `server/tests/ts/` at `43ce581`, run with that commit's `backend/`) and are never
recomputed. Two deliberate departures, each derived from its recording by hand in the test, which says so: #182 changed
`excerpt_of` (the "text" Story's excerpt in `tests/test_evidence.py`), and #270 changed what a GKG run reads after a gap of over
two hours (`tests/test_ingestion_gdelt.py`, `tests/test_ingestion_gdelt_run.py`). To record again, check out `43ce581` and read the generator's header. The Express/FastAPI request-level parity
harness (`-m parity`, `server/parity/`) was removed with the reference; `server/parity/dev_keys.py` stays because the live Clerk
acceptance scripts in `web/parity/live/` use it. Its record of what was compared is `docs/verification/stage-01/` (local).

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

## Identity (S01-06, #125)

Clerk signs people in; the local `users` row is the owner key and the only source of role and active
state. `users."clerkUserId"` (revision `0002`, nullable, unique) maps a Clerk user to the row. Never link
by email.

Every authenticated route depends on `tessera.auth.deps.current_user` (or `require_role`). It reads
`Authorization: Bearer <Clerk session token>` (the header only, never a cookie), verifies it without a
network call, takes `sub`, and loads the user by `clerkUserId` on every request. Missing or bad token:
401. No local row: 401 "Token identifies a user that no longer exists". Inactive: 401 "This account is
deactivated". Claims and metadata beyond `sub` are never read, so a token cannot grant a role.

Settings (environment or `server/.env`):

| Variable | Meaning |
|---|---|
| `CLERK_JWT_KEY` | the instance's PEM public key (networkless verification) |
| `CLERK_AUTHORIZED_PARTIES` | comma separated origins allowed as the token's `azp`, e.g. `http://localhost:3000` |
| `CLERK_ISSUER` | the Frontend API URL; when set, `iss` must equal it (Clerk's SDK does not check it) |
| `CLERK_SECRET_KEY` | Backend API calls: verified email, `external_id`, password confirmation/updates and deletion |
| `TEST_SESSION_PUBLIC_KEY` | tests only; see below |

With no `CLERK_JWT_KEY` every token is refused (the app still starts).

`POST /auth/register` is "complete local registration": a verified Clerk session with no local user, body
`{role}` (`student` or `investor`), the email taken from Clerk's verified primary address, `external_id`
set to the local UUID. `POST /auth/login` is retired. `PATCH /auth/me` keeps the reference password
fields and validation, checking the current password and updating the credential through Clerk.
Email changes require Clerk's verified primary address before the local row follows.
`DELETE /auth/me` requires `{currentPassword}`, checked through Clerk before the same cascades and
last-admin guard as the reference. The local deletion and a `clerk_pending_deletions` intent commit
together. Confirmed Clerk deletion removes that intent; a failure or interruption leaves it for
`tessera reconcile-identities --apply`. Session verification rejects non-session bearers before SDK dispatch.

Admin is never self-registered:

```bash
cd server && uv run tessera provision-admin --clerk-user-id user_xxx   # refuses sk_live_ keys without --allow-live-keys
```

Test sessions: `TEST_SESSION_PUBLIC_KEY` makes the app trust a local key pair (`tessera.auth.testing`
signs Clerk-shaped tokens: `sub`, `sid`, `azp`, `iat`, `nbf`, `exp`) and use an in-memory Clerk. `Settings`
refuses to build when it is set beside `CLERK_SECRET_KEY` or `CLERK_JWT_KEY`. The pytest fixtures pass
`_env_file=None` so `server/.env` (real dev keys) never reaches a test.

## Ingestion worker (S01-19)

The Admin trigger `POST /api/v1/ingestion/connectors/{id}/run` publishes the Celery task `ingestion.run_connector.v1`
(`{"connectorId": ...}`, queue `ingestion`) and answers `202`. A worker executes it:

```bash
cd server/extract && npm ci          # once: the Readability CLI the extraction pass runs (Node 22)
cd server && uv run tessera worker   # own terminal; needs DATABASE_URL and REDIS_URL; concurrency 1
```

Run history is read from Postgres, so the console renders with the worker stopped. A second trigger for a connector whose job is
queued or running adds nothing: a Redis key `tessera:ingestion:run:<connectorId>` (value: the Celery task id) plays the part of BullMQ's `jobId: connectorId`. Postgres delivery receipts also guard queued and active work after Redis loss. Reconcile an abandoned receipt before deleting a leftover Redis key (see the jobs section below).

The same worker runs the GDELT GKG and DOC connectors (S01-20) and the tick, task `ingestion.tick.v1`: it enqueues every enabled
connector, then deletes expired GDELT rows (`ingestion/retention.py`, the reference's rule: `metadata_only`, stored over 7 days ago,
discovered by a GDELT connector or by none, in no Story and in no frozen EvidenceSet). Beat schedules it; publish an extra tick by hand
with `cd server && uv run tessera tick` (needs `REDIS_URL`; a worker must be running to execute it). **The first tick on a restored
corpus prunes every old firehose Article and the EntityEdges and annotations that cascade with them** (D87): run it on a clone first.

An existing (adopted) database needs `uv run alembic upgrade head` after `tessera-db adopt` to get identity revision `0002` and delivery receipts `0003`.

## Clustering worker (S01-21)

The Admin trigger (`POST /api/v1/clustering/runs`) publishes `clustering.run.v1` on queue `clustering` and answers `202`; a worker
runs the pass (`clustering/run.py`, the port of `runClustering`) and writes the run record. Run it in its own terminal:

```
cd server && uv run tessera clustering-worker   # needs DATABASE_URL and REDIS_URL; concurrency 1
```

One Redis key, `tessera:clustering:run:clustering-run`, is the constant dedupe job id (7 day backstop while queued, 1 hour once a worker has the
job; the same lock in `tessera/jobs.py` the ingestion queue uses), so a second trigger while a run is queued or running adds nothing. The
tick task `clustering.tick.v1` publishes through the same lock, so scheduled and manual work share one guard.
A merge and an unmerge are synchronous Admin writes, not worker jobs. An unmerge restores both Stories' spans and the
restored one's `createdAt`, which the Node reference didn't (D91); `lastUpdatedAt` stays new.


## Re-embedding (PV-05, #198; ADR-0040)

`articles.embeddingModel` and `stories.embeddingModel` (Alembic `0005`) name the model that made each stored vector: the configured
`EMBEDDING_MODEL`, or `mock`. `legacy` marks every vector that existed before versioning (its model was never recorded), and `mixed` on
a Story means its accepted members' vectors came from different models. Every writer of an Article vector or a centroid sets it; a
NULL vector has a NULL model.

```
uv run tessera re-embed                                # counts per model, how many would move; changes nothing
uv run tessera re-embed --apply [--batch 32]           # move every off-model Article vector, then recompute Story centroids
```

- Run it on a clone, with the workers stopped; it refuses the database named `tessera`, and refuses when the embedding settings resolve
  to the Mock (`--allow-mock` is for tests). It needs `DATABASE_URL` and the `EMBEDDING_*` settings the clustering worker reads.
- An Article's vector and model change in one UPDATE; the vector is never set to NULL, so no pending proposal is voided and no
  `storyId` or `storyAssignmentStatus` changes. Each batch commits, so an interrupted run resumes: a rerun touches only Articles not
  yet on the target model. Centroids are recomputed once at the end, so a stopped run leaves them on the old model until a rerun.
- It does not recalibrate the clustering thresholds, rescore `storyAssignmentScore`, or clear the Redis caches (a search cache key
  already includes the model); those are PV-22 and PV-23.

## Graph worker (S01-22)

The Admin trigger (`POST /api/v1/graph/resolution-runs`) publishes `graph.run.v1` on queue `graph` and answers `202`; a worker runs the
entity resolution pass (`graph/resolution.py`, the port of `runEntityResolution`) and writes the run record. Run it in its own terminal:

```
cd server && uv run tessera graph-worker   # needs DATABASE_URL and REDIS_URL; concurrency 1
```

One Redis key, `tessera:graph:run:graph-run`, is the constant dedupe job id (same lock and TTLs as clustering), and
`graph.tick.v1` publishes through the same lock for Beat. A pass is one transaction: a failure leaves the
previous graph and writes a `failed` run row. A merge decision (`PATCH /graph/merge-proposals/:id`) is a synchronous Admin write. Merges and
refusals are remembered by normalized name (`entity_aliases`, `entity_merge_refusals`), never by Entity id. The merge thresholds are
`GRAPH_ENTITY_MERGE_AUTO_SIMILARITY` and `GRAPH_ENTITY_MERGE_REVIEW_SIMILARITY` (the review bar must stay below the automatic one) and the
edge bound is `GRAPH_EDGES_PER_ENTITY`.

## Moving existing accounts to Clerk (S01-07, #126; ADR-0043)

Both commands read `DATABASE_URL`, `REDIS_URL` (required by `Settings` even here) and `CLERK_SECRET_KEY`, refuse
the database named `tessera`, and refuse an `sk_live_` key without `--allow-live-keys`.

```bash
cd server
uv run tessera import-users --dry-run          # print the plan, change nothing
uv run tessera import-users                    # create Clerk users for unmapped local users
uv run tessera reconcile-identities            # report drift (exit 1 while any remains)
uv run tessera reconcile-identities --apply    # fix only: dangling clerkUserId, logged Clerk deletions
```

`import-users` sends the local email as a `reserved` address, the existing bcrypt digest (`password_hasher: bcrypt`)
and `external_id` = the local UUID, then stores the Clerk id in `clerkUserId` row by row, so a second run changes
nothing and an interrupted run resumes. It skips `*@tessera.local` and `*+clerk_test@example.com` fixtures
(`--include-fixtures`, development instances only; Clerk refuses `.local` addresses, see discrepancy D34), inactive users (`--include-inactive`; they stay
refused locally) and rows without a bcrypt digest. A Clerk user that already has a local user's email, and local emails
that differ only by case, are reported and never linked or merged. It makes at most 80 Clerk calls per 10 seconds; a
Clerk outage or 429 stops the run, and re-running resumes. Output prints emails and ids, never digests.

`reconcile-identities` never changes a role, never reactivates a user and never points a mapping at a different
local UUID. `web/parity/live/run-import.sh` is the live acceptance run: imported accounts sign in with their old password.

## Scheduler ownership and recovery (S01-23)

`cd server && uv run tessera beat` owns the UTC schedules: ingestion and the heartbeat ping at second 0 of each quarter hour, clustering hourly at :05,
and graph resolution hourly at :20. Start the three existing workers in separate terminals, each with concurrency 1. Beat
refuses another owner; Beat and workers refuse remaining BullMQ repeatables in their Redis. A 30-second lease renews at most
every five seconds. Beat exits on lease loss or Redis failure; restart it after inspecting the outage. Missed intervals are
not replayed. GKG's cursor still heals its bounded gap on the next connector run. The heartbeat ping is withheld when no ingestion
run succeeded in the last hour, when a delivery receipt of any pipeline has been open for longer, or when clustering passes fail and none
has succeeded for three hours: look there before suspecting Beat.

Upgrade a clone to Alembic `head` before starting workers or accepting Admin triggers. Revision `0003` adds `job_deliveries`;
it does not change domain rows. Domain run history remains in Postgres and renders with workers stopped. Publication records
`queued` before sending; execution changes it to `running` before writes or providers. Duplicate task IDs are consumed without
repeating work. A session advisory lock serializes the subject even if Redis loses its keys. Redis active keys renew every ten
seconds. Completed receipts are retained, so old deliveries cannot repeat after Redis loss.

There are no automatic task or publish retries. A killed worker leaves an unresolved `running` receipt; an uncertain broker
write or a transport failure of a synthesis call leaves `unknown`. Later triggers are accepted but cannot start that subject until an
operator reconciles the receipt. Never clear it solely because its Redis key expired. The calls of a clustering pass are the exception
(`repeatable`). A lost embedding answer fails the pass, and the next one embeds what is still missing. A lost Thread pick is asked again
by the next pass, and a lost name leaves the medoid title. The full per-pipeline retry contract,
inspection commands and clone drain rehearsal are in `docs/verification/stage-01/jobs.md` (local verification record).

The switch from Node is done (S01-27, 2026-11-17) and `scripts/bullmq-jobs.cjs` went with the reference. Beat and the workers
still refuse a Redis that holds BullMQ repeatables (`tessera.jobs.refuse_bullmq_schedules`), so a stale Redis from the old stack
fails loudly; inspect and clear its `bull:*` keys by hand after reconciling them against Postgres run rows. An active locked
job is never forced open.

## Embedding bench (PV-04, #197; ADR-0045)

Measures which embedding model finds the Articles a reader should see together, and whether two hosts serving the same weights
agree. Run it against a restored clone, never the `tessera` database (refused even with `TESSERA_ALLOW_REFERENCE=1`); it needs only `DATABASE_URL`.
It creates a scratch table `bench_vectors` on the clone, outside Alembic, and drops its rows for Articles no longer embedded.

```
uv run tessera embedding-bench cases  --out cases.json
uv run tessera embedding-bench run    --cases cases.json --candidates candidates.json --out DIR [--max-tokens 7000000]
uv run tessera embedding-bench parity --a NAME --b NAME --out DIR
```

- `cases` writes one case per Article that is an accepted member of a Story with at least two accepted members holding stored
  vectors; its relevant set is the other members. The file is `{"version": 1, "cases": [...]}`; `kind: "query"` cases are reserved
  for spec 02, and `run` skips and counts any kind it does not know.
- `candidates.json` is a list of `{"name", "api_base", "model", "input_style", "api_key_env"}`. `api_key_env` names the
  environment variable that holds the key; keys never go in a file or a report. `input_style` is `prefix`, `input_type`, `plain`
  (bge-m3) or `instruct` (Qwen3-Embedding). `{"name": "mock1", "api_base": "mock"}` is the only way to get the Mock.
- `run` embeds every Article that has a stored vector (title and analysis text, cut to 24,000 characters), per candidate, into
  `bench_vectors`, then writes `DIR/report.md` and `report.json`: recall@5, MRR@10 and the failed-embedding count per candidate,
  beside the stored vectors scored as "current model (formed these Stories, so biased upward)". Re-running resumes: a candidate
  embeds only the Articles it lacks, matched by candidate name only, so give a changed model, host or input style a new name. It refuses to start if characters / 4 over the remaining hosted work exceeds `--max-tokens`,
  and stops if a host returns a vector that is not 1024 wide. A failed batch is retried one Article at a time.
- `parity` writes `DIR/parity.md` and `parity.json`: per-Article cosine between two candidates, with min, 1st percentile and mean.
  It exits 1 unless the minimum is at least 0.99, and lists the Articles below it.

## Embedding calibration (PV-22, #215; ADR-0045)

Read-only over two clones of one snapshot, `--old` with the vectors as stored and `--new` after `tessera re-embed --apply`. It maps
the clustering threshold, the pending-review floor, the near-duplicate floor and the search cutoff by quantile matching and writes
`DIR/report.md`; it changes no setting. Both URLs are refused when they name `tessera`, even with `TESSERA_ALLOW_REFERENCE=1`.

```
uv run tessera embedding-calibrate --old URL --new URL --out DIR
```

Exit 1 when a value has no mapping (a share of 0 or 1); the report is still written.

## Generation acceptance (PV-06, #199; ADR-0045)

Measures whether a synthesis candidate produces cited analyses Tessera accepts, through `run_generation`, the seam the API calls.
Run it on a restored clone, never the `tessera` database (refused even with `TESSERA_ALLOW_REFERENCE=1`): `run` writes
GenerationRuns. The provider is the configured one (`SYNTHESIS_*`); the Mock only with `SYNTHESIS_PROVIDER=mock` set explicitly.

```
uv run tessera generation-acceptance cases  --count N --out cases.json
uv run tessera generation-acceptance run    --cases cases.json --out DIR [--max-calls 20]
uv run tessera generation-acceptance stored --provider ORIGIN --model ID --out DIR
```

- `cases` picks the N most recently updated Stories with at least two accepted members, ordered by Story id, each with both
  Lenses. Every candidate runs the same file.
- `run` writes `DIR/report.md` and `report.json`: per case the outcome, status, `failureCode` and duration (`completedAt -
  startedAt`); totals for valid JSON (completed + `schema_violation` + `invalid_citations` + `below_claim_floor`, over attempted),
  citation pass (completed over valid JSON), `provider_error` and duration; then the first ten completed outputs as plain text.
  A run reused under ADR-0027's key costs no call. `--max-calls` is a hard cap: a repair that would pass it is never sent, its
  case reads `stopped_mid_case`, and a later case that would need a call reads `not_run`; both leave a frozen EvidenceSet and no
  run. Cases past the cap are still tried, so one that reuses a run still reads `reused`.
- `stored` reports the same totals from runs already on the clone for one provider origin and model, with no provider call.

## Threads (S05-02, #275; ADR-0047)

A clustering pass ends with `join_threads` (`clustering/threads.py`): each new Story is asked about once, with one to three calls to the
model that names Stories. `stories."threadId"` is the Thread (Alembic `0006`), and `"threadAskedAt"` when it was answered. A failed call
leaves that NULL, logs a warning and is tried again by the passes of the next 48 hours; it never fails a pass. The naming call also fills
`"shortHeadline"` and `"grave"`. A NULL `grave` means that no model answered yet, and has to be read as Grave.

`DELETE /api/v1/stories/:id/thread` (Admin) takes a Story out for good: `"threadRemovedAt"` keeps it from being asked about or offered again,
and from taking the Thread of a Story merged into it.

Stories from before that get all three from one command, oldest first. **It costs money:**

```
uv run tessera fill-threads --max-calls 0      # asks nothing; how many Stories and how many calls at most
uv run tessera fill-threads --max-calls N      # stops at N calls, 3 or more; run it again to go on
```

It needs `DATABASE_URL` and the `SYNTHESIS_*` settings, writes to the database it is given, and refuses `tessera` without
`TESSERA_ALLOW_REFERENCE=1`. Each Story is stored as it is answered. It goes past a failed call, and stops with exit code 1 after five
in a row. The Stories S05-01 exported (304, with headlines for 214) need 613 calls at most. No Story is renamed.

## Thread acceptance (S05-01, #274; ADR-0047)

Measures whether the configured model finds the earlier Story a new one continues, through `earlier_stories` and
`pick_earlier_story` (`clustering/threads.py`), against `tests/fixtures/thread_marks.json`: an affair or none for each of the 304
real Stories the Preview held on 2026-12-29, marked by hand before the first run on them. Run it on a clone with those Stories, never on `tessera`
(refused even with `TESSERA_ALLOW_REFERENCE=1`). The connection is read only. The Mock only with `SYNTHESIS_PROVIDER=mock`.

```
uv run tessera thread-acceptance --marks tests/fixtures/thread_marks.json --out DIR --max-calls N [--part tuning|bar|all]
```

- A pick is one to three calls: the same question with the candidates in another order, until no link is left. `--max-calls 0` asks
  nothing and says how many calls the run needs at most. A run cut off by the cap, or with a failed call, gets no verdict.
- The list puts each Story in a part. `--part tuning` asks only about those open to prompt work. `bar` asks about the others, and
  only those count: nine of ten picks right, and half of the Stories that continue one get a right pick.
  Once its answers are read, a `bar` Story can only be a `tuning` one. All 304 are now, so the next test needs new Stories.
- `DIR/report.md` lists right, wrong and missed picks with both titles, and apart from them the marked links that weren't among the
  candidates. A wrong pick for a Story that does continue something is both wrong and missed.
- A list that doesn't fit the database (a Story without a mark, a mark without a Story) is refused.
