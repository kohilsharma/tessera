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

Built as a course capstone (Node/Express/TypeORM/PostgreSQL/React, JWT + RBAC), though the
architecture is meant to outlive the course. It runs locally. Nothing is deployed.

## Product rework

The course is complete. The [seven ordered specifications](docs/specs/startup-rework/README.md)
define the student-first product rework: migration, usable news evidence, Story intelligence,
private research, redesign, learning/tutor and release verification. They have received an
independent review. Stage 01, the migration to FastAPI and Next.js, is approved and tracked as
GitHub epic #119; no new-stack code exists yet. The implementation described below remains the
current Node/Express/Vite baseline.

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

You need Node 22+, npm 10+, and Docker with Compose. Your user has to be able to run `docker`
without `sudo` or the test suite won't work either (`sudo usermod -aG docker $USER`, then start a
new shell).

Postgres and Redis run in Compose. The API and the frontend run natively, which is deliberate
(ADR-0015).

```bash
docker compose up -d                       # Postgres on 5433, Redis on 6380

cd backend
npm install
cp .env.example .env                       # then put a real value in JWT_SECRET
npm run migrate
npm run seed
npm run dev                                # http://localhost:4000

cd ../frontend
npm install
npm run dev                                # http://localhost:5173
```

The ports are offset from the usual 5432/6379 on purpose, so they don't fight with anything already
running on your machine. `npm run migrate` is what creates the `vector` extension, so it has to
happen before anything touches an embedding. And there is no fallback `JWT_SECRET` on purpose —
`openssl rand -hex 32` will do.

Sign in at `/login`. Seeding makes one user per role, all on the same password (`tessera-demo`,
unless you set `SEED_PASSWORD`): `student@tessera.local`, `investor@tessera.local`,
`admin@tessera.local`.

**Seeding is the only way an Admin ever exists.** `POST /auth/register` will only make you a
Student or an Investor, because Admin is assigned rather than self-served. Skip `npm run seed` and
`/dashboard/admin` is a page nobody on the system can open. The seed is idempotent, so re-run it
after any migration; it also plants five graph-fixture reports and runs entity resolution, so
`/graph` has cited nodes and edges on a clean deploy without waiting for live ingestion.

### Clean demo on the Python/Next stack

This path needs Python 3.13 and `uv`, plus Node 22/npm for Next and the Readability CLI. It uses
no Express process or TypeORM migration command. Seeding creates a demo; restore existing data
with the adoption procedure in `server/README.md` instead.

Use an empty database and separate Redis database and uploads directory. The working reference
database `tessera` and `backend/uploads/` must stay untouched until cutover. These commands create
`tessera_demo`; if that name already exists, choose another empty database rather than deleting it.

```bash
docker compose up -d
docker compose exec postgres createdb -U tessera tessera_demo
cd server
uv sync
```

Create `server/.env` with these values. Obtain the secret key, JWT public key and Frontend API
URL from the same Clerk Hobby **development** instance. Paste the JWT public key as a quoted
multiline PEM. The seed refuses production `sk_live_` keys and stops if an identity import fails.

```dotenv
DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_demo
REDIS_URL=redis://localhost:6380/2
UPLOADS_DIR=uploads
CLERK_SECRET_KEY=sk_test_...
CLERK_JWT_KEY="-----BEGIN PUBLIC KEY-----
...
-----END PUBLIC KEY-----"
CLERK_ISSUER=https://YOUR-INSTANCE.clerk.accounts.dev
CLERK_AUTHORIZED_PARTIES=http://localhost:3000
EMBEDDING_PROVIDER=mock
SYNTHESIS_PROVIDER=mock
MARKET_PROVIDER=mock
```

Alembic reads `DATABASE_URL` from the shell; the application commands also read `server/.env`.

```bash
DATABASE_URL=postgres://tessera:tessera@localhost:5433/tessera_demo uv run alembic upgrade head
uv run tessera seed
cd extract && npm ci && cd ..
uv run uvicorn tessera.app:create_app --factory --port 8000
```

Run these in separate terminals, each from `server/`. There is one Beat and three workers, each
at concurrency 1. They must use the same demo database and isolated Redis URL.

```bash
uv run tessera worker
uv run tessera clustering-worker
uv run tessera graph-worker
uv run tessera beat
```

In `web/.env.local`, set `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=pk_test_...` and
`CLERK_SECRET_KEY=sk_test_...` for the same development instance, then start Next:

```bash
cd web                                   # from the repository root
npm ci
npm run dev                              # http://localhost:3000; API on 8000
```

Sign in at `/login` with `student+clerk_test@example.com`, `investor+clerk_test@example.com`, or
`admin+clerk_test@example.com`; new accounts use `tessera-demo`. Clerk rejects the reference's
`.local` addresses, so this demo uses Clerk test addresses. Existing passwords, roles and active
states are preserved. The seed imports these accounts through `import_users`, embeds only with
the Mock, and creates 12 multi-source Stories, a covered Brief and a cited graph. An unchanged
rerun preserves database rows, identity mappings and cover files and skips graph resolution.
The shipped PromptTemplate is created by Alembic only when the prompt table is empty.

`uv run tessera seed --allow-non-fixture-users` explicitly permits a database that also contains
other users; those users are not imported or changed. This flag still refuses the reference
database and production Clerk keys. The seed removes the retired `Meridian Wire RSS` placeholder
and converges seed-owned connector endpoints and full-text flags, while preserving an Admin's
`enabled` choices. Beat then schedules the enabled feeds, so workers will contact those sources.

### The worker

Ingestion, clustering and entity resolution happen in a separate process. It needs its own
terminal:

```bash
cd backend && npm run worker
```

It drains three queues on a schedule: ingestion on the quarter hour, clustering at :05, graph
resolution at :20. The Admin console's Run buttons put work on those same queues rather than doing
anything themselves, so there is only ever one execution path, and what you demo is what actually
runs. Run history is read out of Postgres and not the queue, which means the Admin console still
renders fine with the worker stopped — pressing a button then just queues the work for whenever it
comes back up.

Worth knowing before you sit and watch it: everything ingestion produces lands as an **Unclustered
Article**, which is invisible to browse and search, and it stays that way until clustering picks it
up. Only articles carrying text are eligible, and a Story still needs two Publishers, so plenty of
firehose rows never leave that state by design. A first hour of ingestion can easily cluster
nothing at all, and that isn't a bug. A tick works the fleet one connector at a time and the GKG
firehose alone is ~700 rows per window, so expect about a minute of work per tick.

### Providers, and running without any keys

It's meant to work with none. With no embedding key you get a network-free mock provider; with no
synthesis key you get a deterministic mock writing the analysis, and new Stories come out named
`[mock] <headline>`, which is the demo being honest that no model named them. If a hosted provider
is configured but unreachable, search drops back to lexical-only results instead of erroring.

Hosted providers need their model id set explicitly (`EMBEDDING_MODEL`, `SYNTHESIS_MODEL`), so model
ids stay deployment configuration rather than becoming defaults in the code. `.env.example`
documents the rest, including the thresholds. Evidence text does leave the process for the hosted
embedding and synthesis providers. Cost and data handling depend on the configured host/model;
ADR-0033 records provider history and does not promise a no-training contract.

If you point synthesis at a reasoning model, give it room: it spends most of a completion budget
thinking before it answers, so `SYNTHESIS_MAX_TOKENS` (default 4000) and `SYNTHESIS_TIMEOUT_MS`
(default 180000) exist to be raised rather than discovered.

One trap: **switching embedding providers means re-embedding everything.** The two vector spaces
have nothing to do with each other, and mixing them returns nonsense quietly rather than failing.
Re-running the seed won't fix it either, since seeding is idempotent and skips what already exists.
For a disposable course demo only, the following reset deletes the database volume. Preserve
real data and frozen evidence before changing vector spaces; the product migration follows the
versioned transition contract in the specs. This is not a product migration procedure:

```bash
docker compose down -v && docker compose up -d
cd backend && npm run migrate && npm run seed
```

## Where things are

`/` is the signed-out front door, and everything below it needs an account. `/stories` is the
corpus and `/stories/:id` is one Story with its cited analysis, coverage spectrum
and timeline. `/search` is hybrid search, Postgres full-text and pgvector cosine fused by
reciprocal rank, and `/timeline` reads a search as one lane per Story. `/graph` draws the
co-occurrence graph, bounded so it stays legible, and `/graph/entities/:id` is one name's
neighbourhood with the reporting sitting under every link. `/briefs` is where the owned artifacts
live, `/study` is the flashcards, `/dashboard/:role` covers the three dashboards, and `/status` is
a live health check if you want to confirm the API is actually up.

```
backend/
  src/ingestion/     runConnector          RSS/Atom, GKG firehose, DOC, Readability
  src/clustering/    runClustering         embed, centroid, nearest Story
  src/generation/    runGeneration         freeze evidence, then cited claims
  src/graph/         runEntityResolution, loadGraphView
  src/timeline/      buildTimeline         takes a set of Articles, never a query
  src/market/        quotes and in-house indicators behind one provider seam
  src/worker.ts      separate process, three BullMQ queues
frontend/            Vite + React, Base UI, Recharts, Cytoscape.js for the graph
docs/adr/            41 decision records; an ADR beats the spec where they disagree
docs/architecture/   four generated diagrams: data model, request lifecycle,
                     async pipeline, caching layers
```

A few of those choices are deliberately not the obvious ones. The knowledge graph is plain Postgres
tables and recursive CTEs rather than a graph database. The queue is Redis and BullMQ rather than
cron. Model ids always come from environment config. The reasoning for each is in `docs/adr/`.

## Tests

```bash
cd backend  && npm test
cd frontend && npm test && npm run build
```

Backend tests drive the real Express app with `supertest` against a real Postgres, spun up per run
by Testcontainers, so there's no test database to set up by hand. You do need Docker working. Redis
is deliberately left out of the test stack and the single enqueue call is stubbed instead. The
frontend suite is Vitest, jsdom and React Testing Library over the components that carry real state
logic, asserting the four UI states with a stubbed `fetch` — no database, no running backend.

There is no lint script in either package yet, so don't claim lint passes.

Checks that hit real third-party endpoints are opt-in behind env flags (`GDELT_LIVE_SMOKE`,
`SYNTHESIS_LIVE_SMOKE`, `EXTRACTION_LIVE_SMOKE`). The extraction one takes about a minute because
it paces itself to one request per publisher every two seconds.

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

Typed relations were deferred in the course build (ADR-0019) and are planned in product spec 03.
Monitoring and alerting were outside the graded build. The current product direction is recorded
in ADR-0038/0041 and the ordered specs; existing Investor functionality remains preserved.

The course evaluation harness scoped in ADR-0011 (clustering precision and recall against the
labelled fixtures, plus the generation validation pass rate) was never built.
