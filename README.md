# Tessera

Tessera collects reporting from a lot of outlets, groups related articles into Stories as those
stories develop, and produces analysis where every claim points back at the reporting it came from.

The thing that makes that work is the ordering. Before any model gets called, Tessera pins down the
exact article snapshots it is allowed to use: an **EvidenceSet**, immutable, with stable ids (`A1`,
`A2`, and so on) and a SHA-256 over the lot. The model may cite those and nothing else. The
citations are then checked in backend code that sits underneath the prompt, so no amount of prompt
tuning can reach it. A claim citing something that isn't in the set gets dropped before anyone sees
it.

That is the whole idea. You should be able to check the analysis rather than trust it.

## At a glance

| | |
|---|---|
| What it does | Collects news from several sources, groups it into Stories, and writes analysis with a citation on every claim |
| How citations are checked | In backend code, after the model answers. A claim that cites anything outside the frozen EvidenceSet is dropped |
| Search | Postgres full-text and pgvector similarity, combined with reciprocal rank fusion |
| Retrieval benchmark | recall@5 of 0.93 and MRR@10 of 0.95 with bge-m3, on 257 cases over 2,495 articles ([#214](https://github.com/kohilsharma/tessera/issues/214) has the method and its limits) |
| Background work | Celery, with separate queues for ingestion, clustering and the knowledge graph |
| Stack | Python, FastAPI, SQLAlchemy, PostgreSQL/pgvector, Redis, Next.js |
| Status | Runs locally and is still in development |

Built as a course capstone on Node/Express/TypeORM/React, then moved (stage 01) to FastAPI,
SQLAlchemy, Alembic, Celery, Next.js and Clerk, with PostgreSQL/pgvector and Redis unchanged. It runs
locally. Nothing is deployed.

## Product rework

The course is complete. The [seven ordered specifications](docs/specs/startup-rework/README.md)
define the student-first product rework: migration, usable news evidence, Story intelligence,
private research, redesign, learning/tutor and release verification. They have received an
independent review. Stage 01, the migration to FastAPI and Next.js, is finished (GitHub epic #119,
closed). The Express/TypeORM/BullMQ/Vite reference was removed in #147; its last commit is
`43ce581`, and `git show 43ce581:backend/<path>` reads any file. Stages 02-07 are not yet approved.

Use the [documentation guide](docs/README.md) for current references and the
[archive](docs/archive/README.md) for the completed course plans and dated research.

## What's in it

**Ingestion** reads four sources through one connector seam: curated RSS and Atom feeds, GDELT's GKG
firehose (a new window every 15 minutes), GDELT's DOC API, and Readability extraction off publisher
pages. Identity is the canonical URL, so when two connectors sight the same page the second one
*enriches* the row rather than making a duplicate. Every Publisher carries a Terms Class, and that
is what decides whether its text can be served at all. RSS 2.0 and Atom 1.0 share the `rss`
connector kind; adding format support does not enable a new source automatically.

**Clustering** embeds each article, compares it against Story centroids, and assigns it to the
nearest Story over a similarity threshold, with time as a hard gate. Two Publishers have to
corroborate each other before a Story exists at all: a Story of one is not a Story. Assignments
that fall just under the threshold go to a review queue instead of being guessed at.

**Generation** picks its evidence deterministically, freezes it, then writes cited claims under one
**Lens**. There are two, `student_context` and `investor_implication`, and the reader's role picks
which one rather than the reader choosing from a menu. That is what makes the Student and Investor
products actually different output instead of the same output with a flag on it. Investor analysis
has to state stakeholders, mechanisms and uncertainty, and validation throws out anything that
reads as a buy/sell recommendation or a price target.

**The knowledge graph** resolves entities out of the firehose annotations and links names that got
reported together. Every edge carries the article it was seen in, so any line in the picture opens
onto the reporting underneath it.

**Timelines** put a Story's reporting on the same axis as the analytical events that happened to it
(evidence freezes, finished generation runs). A search can be read the same way, one lane per
Story.

The three roles get different endpoints and different data, not different permissions over one
screen. Students get guided reading, cited flashcards on a spaced-repetition schedule, and their
own IntelligenceBriefs. Investors get consensus and contradiction across sources, publisher-leaning
spectrums with a blindspot signal, market indicators computed in-house against resolved tickers,
and uncertainty stated rather than smoothed over. Admin is an operator role, not a Brief owner:
connectors, the review queues, generation failures, user management, and versioned prompt tuning.

## Getting it running

You need Python 3.13 with `uv`, Node 22+ with npm 10+ (Next.js, and the Readability CLI the extraction
pass shells out to), and Docker with Compose. Your user has to be able to run `docker` without `sudo`
or the test suite won't work either (`sudo usermod -aG docker $USER`, then start a new shell).

Postgres (pgvector) and Redis run in Compose. The API, the Celery workers and Next run natively,
which is deliberate (ADR-0015).

```bash
docker compose up -d                       # Postgres on 5433, Redis on 6380
```

The ports are offset from the usual 5432/6379 so they don't fight with anything already running on
your machine. Give each environment its own database, its own Redis database number and its own
uploads directory. A database named `tessera` is the founder's working data: the app, Alembic and
the seed refuse it unless `TESSERA_ALLOW_REFERENCE=1`, which only the founder-run switch sets.

Pick one of the two setups below, then run the stack.

### Setup A: a clean demo

Seeding creates a demo with fixture accounts, 12 multi-source Stories, a covered Brief and a cited
graph. These commands create `tessera_demo`; if that name already exists, choose another empty
database rather than deleting it.

```bash
docker compose exec postgres createdb -U tessera tessera_demo
cd server
uv sync
cp .env.example .env                       # then edit it as below
```

In `server/.env` set `DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_demo` and
`REDIS_URL=redis://localhost:6380/2`, and take `CLERK_SECRET_KEY`, `CLERK_JWT_KEY` (a quoted multiline
PEM) and `CLERK_ISSUER` from a Clerk Hobby **development** instance. Leave the three providers on
`mock`. The seed refuses production `sk_live_` keys and stops if an identity import fails. Every
variable is documented in `server/.env.example`.

```bash
DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_demo uv run alembic upgrade head
uv run tessera seed
(cd extract && npm ci)
```

Alembic reads `DATABASE_URL` from the shell; the application commands also read `server/.env`.
Sign in with `student+clerk_test@example.com`, `investor+clerk_test@example.com` or
`admin+clerk_test@example.com`; the seeded accounts use the password `tessera-demo`. Clerk rejects `.local`
addresses, so the fixtures use Clerk test addresses. The seed imports them through `import_users`,
embeds only with the Mock, and leaves an unchanged rerun with the same rows, identity mappings and
cover files. **Seeding is the only way a fixture Admin exists**; any other Admin comes from
`uv run tessera provision-admin --clerk-user-id user_xxx`, because `POST /auth/register` only makes a
Student or an Investor.

`uv run tessera seed --allow-non-fixture-users` permits a database that also holds other users; they
are not imported or changed. It still refuses the reference database and production Clerk keys. Beat
then schedules the enabled feeds, so workers will contact those sources.

### Setup B: existing data

For a database made by the old TypeORM migrations (a restored clone of the founder's data, or a
backup restored with `scripts/recovery.sh restore`, usage in `scripts/recovery.sh help`):

To make an isolated clone from a snapshot, run `scripts/restore-verify.sh template SNAP` and then
`scripts/restore-verify.sh clone tessera_ref_<timestamp> tessera_clone`. Create `server/.env` from
`.env.example` with the Clerk development keys as in Setup A; set the database and Redis in the shell:

```bash
cd server
export DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_clone
export REDIS_URL=redis://localhost:6380/2
uv run tessera-db adopt                    # checks the schema, stamps Alembic 0001, changes no table
uv run alembic upgrade head                # identity, delivery receipts, the shipped PromptTemplate
uv run tessera import-users --dry-run      # then without --dry-run; maps accounts to Clerk
(cd extract && npm ci)
```

Never run TypeORM migrations against an adopted database: Alembic is the only schema writer. Set
`UPLOADS_DIR` to the directory that holds the covers, as an absolute path. `server/README.md` has the
adoption, identity-import and recovery detail.

### Running the stack

Run these in separate terminals, each from `server/`, with the same `DATABASE_URL` and `REDIS_URL`.
There is one Beat and three workers, each at concurrency 1:

```bash
uv run uvicorn tessera.app:create_app --factory --port 8000
uv run tessera worker                      # ingestion queue
uv run tessera clustering-worker
uv run tessera graph-worker
uv run tessera beat                        # the only scheduler
```

In `web/.env.local` set `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=pk_test_...` and
`CLERK_SECRET_KEY=sk_test_...` for the same development instance, then:

```bash
cd web
npm ci
npm run dev                                # http://localhost:3000; /api/v1 rewrites to port 8000
```

Sign in at `/login`.

### The worker

Ingestion, clustering and entity resolution run in the Celery workers. Beat schedules ingestion on
the quarter hour, clustering at :05 and graph resolution at :20 (UTC). The Admin console's Run
buttons publish to those same queues rather than doing anything themselves, so there is one
execution path and what you demo is what runs. Run history is read from Postgres, so the Admin
console still renders with the workers stopped; pressing a button then queues the work for whenever
they come back. Another Beat, or leftover BullMQ schedules in the Redis, refuse startup. A killed
worker leaves a delivery receipt that an operator reconciles (`server/README.md`, "Scheduler
ownership and recovery").

Worth knowing before you sit and watch it: everything ingestion produces lands as an **Unclustered
Article**, which is invisible to browse and search, and it stays that way until clustering picks it
up. Only articles carrying text are eligible, and a Story still needs two Publishers, so plenty of
firehose rows never leave that state by design. A first hour of ingestion can easily cluster
nothing at all, and that isn't a bug. A tick works the fleet one connector at a time and the GKG
firehose alone is ~700 rows per window, so expect about a minute of work per tick. **The first tick
on a restored corpus deletes every aged GDELT firehose Article** (7 days, in no Story or EvidenceSet)
and the edges that cascade with them; take a backup first.

### Providers, and running without any keys

It's meant to work with none. With no embedding key you get a network-free mock provider; with no
synthesis key you get a deterministic mock writing the analysis, and new Stories come out named
`[mock] <headline>`, which is the demo being honest that no model named them. If a hosted provider
is configured but unreachable, search drops back to lexical-only results instead of erroring.

Hosted providers need their model id set explicitly (`EMBEDDING_MODEL`, `SYNTHESIS_MODEL`), so model
ids stay deployment configuration rather than becoming defaults in the code. `server/.env.example`
documents the rest, including the thresholds. Evidence text does leave the process for the hosted
embedding and synthesis providers. Cost and data handling depend on the configured host/model;
ADR-0033 records provider history and does not promise a no-training contract.

If you point synthesis at a reasoning model, give it room: it spends most of a completion budget
thinking before it answers, so `SYNTHESIS_MAX_TOKENS` (default 4000) and `SYNTHESIS_TIMEOUT_MS`
(default 180000) exist to be raised rather than discovered.

One trap: **switching embedding providers means re-embedding everything.** The two vector spaces
have nothing to do with each other, and mixing them returns nonsense quietly rather than failing
(ADR-0040: a changed model needs a versioned re-embedding even at the same dimension). Re-running
the seed won't fix it either, since seeding is idempotent and skips what already exists. For a
disposable demo only, drop and recreate the demo database (`dropdb`, `createdb`, then Setup A).
Never do that to real data or frozen evidence.

## Where things are

`/` is the signed-out front door; `/login`, `/register` and `/status` are open too, and every other
route needs an account. `/stories` is the
corpus and `/stories/:id` is one Story with its cited analysis, coverage spectrum
and timeline. `/search` is hybrid search, Postgres full-text and pgvector cosine fused by
reciprocal rank, and `/timeline` reads a search as one lane per Story. `/graph` draws the
co-occurrence graph, bounded so it stays legible, and `/graph/entities/:id` is one name's
neighbourhood with the reporting sitting under every link. `/briefs` is where the owned artifacts
live, `/study` is the flashcards, `/dashboard/:role` covers the three dashboards, and `/status` is
a live health check if you want to confirm the API is actually up.

```
server/
  src/tessera/ingestion/    run_connector         RSS/Atom, GKG firehose, DOC, Readability
  src/tessera/clustering/   run_clustering        embed, centroid, nearest Story
  src/tessera/generation/   run_generation        freeze evidence, then cited claims
  src/tessera/graph/        run_entity_resolution, load_graph_view
                                                  entity resolution, the bounded graph read
  src/tessera/timeline/     build_timeline        takes a set of Articles, never a query
  src/tessera/market/       quotes and in-house indicators behind one provider seam
  src/tessera/celery_app.py, jobs.py              three Celery queues and one Beat
  extract/                  Readability CLI the extraction pass shells out to
web/                 Next.js App Router, Clerk, Base UI, Recharts, Cytoscape.js for the graph
docs/adr/            45 decision records; an ADR beats the spec where they disagree
docs/architecture/   four generated diagrams: data model, request lifecycle,
                     async pipeline, caching layers (drawn for the Express reference)
```

A few of those choices are deliberately not the obvious ones. The knowledge graph is plain Postgres
tables and recursive CTEs rather than a graph database. The queue is Redis and Celery, with one Beat,
rather than cron. Model ids always come from environment config. The reasoning for each is in `docs/adr/`.

## Tests

```bash
cd server && uv run ruff check . && uv run pytest
cd web && npm run typecheck && npm run build && npm test
```

Server tests drive the real FastAPI app against a real Postgres (`pgvector/pgvector:0.8.6-pg16`, pinned because the baseline records the extension version) and
Redis, spun up per run by testcontainers, so there's no test database to set up by hand. You do need
Docker working. The `ts_*.json` fixtures under `server/tests/fixtures/` are values recorded from the
retired Node reference; nothing recomputes them. The web suite is Vitest, jsdom and React Testing
Library over the components that carry real state logic, asserting the four UI states with a stubbed
`fetch`. `web` needs `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY` in `web/.env.local` to
build.

`server/` lints with ruff (default rules; it does not format). `web/` has no lint yet. CI
(`.github/workflows/ci.yml`) runs both lines above on every pull request, with
placeholder Clerk keys, since the build and tests never reach Clerk.

The one check that reaches a provider is opt-in: `SYNTHESIS_LIVE_SMOKE=1 uv run pytest tests/test_synthesis_live.py`
(ADR-0033; it reads `server/.env` and costs money). The GDELT and extraction live smokes belonged
to the Node reference and went with it.

## The other documents

- `CONTEXT.md` — the glossary. Story, Article, EvidenceSet, Lens and the rest mean exactly what
  this file says they mean, in code and in conversation
- `DESIGN.md` — the design system: one token contract, a palette per role, and the four states
  every route has to answer for
- `docs/adr/` — the architecture decisions. Where an ADR and anything else disagree, the ADR wins
- `docs/architecture/` — four standalone diagrams, openable straight from the browser
- `docs/specs/startup-rework/` — the seven reviewed product specifications, in work order
- `docs/archive/` — historical course plans and research, retained for provenance

## Status

Phases 1 through 3.6 are complete: ingestion, clustering, cited generation, the knowledge graph,
both timelines, and the product rebuild that gave the three roles their own theme, the Investor
market panel, and the Admin console its user and connector management.

Stage 01 (the move to the new stack) is built; the exit gate waits on the founder's agreement
(epic #119). Stages 02-07 are specified and not yet approved.

Typed relations were deferred in the course build (ADR-0019) and are planned in product spec 03.
Monitoring and alerting were outside the graded build. The current product direction is recorded
in ADR-0038/0041 and the ordered specs; existing Investor functionality remains preserved.

The course evaluation harness scoped in ADR-0011 (clustering precision and recall against the
labelled fixtures, plus the generation validation pass rate) is not in the repo: a one-off sliver ran
locally on 2026-09-05, and its code was never committed.
