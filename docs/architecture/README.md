# Tessera Architecture

The architecture record for the system as it stood in the Node reference build, with every claim linked to the line of code that
makes it true. Those links are pinned to commit `43ce581`, the last commit before `backend/` and `frontend/` were removed (stage 01,
#147). The same seams now live in `server/src/tessera/` (see `AGENTS.md`, "Seams"); the diagrams below describe the reference's
shape, which the port kept. What changed: three Celery workers (one per queue, concurrency 1 each) and a separate
Beat replaced the one BullMQ worker process, FastAPI replaced Express, Clerk sessions replaced JWT, and Next.js replaced
Vite. The four diagrams are standalone HTML — open them straight from disk, no build step
and no server.

## Diagrams

- [Reader request lifecycle](request-lifecycle.html)
- [Scheduled async pipeline](async-pipeline.html)
- [Evidence-centred data model](data-model.html)
- [Caching layers](caching-layers.html)

## Request lifecycle

`App.tsx` is only the route table and `api/client.ts` is the single frontend fetch layer. A public
read enters an authenticated Express route, verifies JWT/RBAC, reads Postgres, and returns a bounded
view. Search uses `hybridSearchArticleIds()` in
[backend/src/lib/hybridSearch.ts:96](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/lib/hybridSearch.ts#L96), combining Postgres
full-text and hosted-vector ranks with reciprocal rank fusion (`RRF_K = 60`). The search route
rejoins Stories before it serializes an item, so an Unclustered Article cannot leak into a reader
surface ([backend/src/routes/search.ts:111](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/routes/search.ts#L111)).

The shared predicate is [acceptedMembership](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/lib/storyMembership.ts#L17). Evidence
selection uses the same predicate ([backend/src/generation/evidence.ts:121](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/evidence.ts#L121));
graph reads are the documented firehose exception and are bounded inside
[loadGraphView](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/graph/loadGraphView.ts#L188). `buildTimeline()` takes an Article set,
not a query, and returns a computed axis with existing EvidenceSet and GenerationRun events
([backend/src/timeline/buildTimeline.ts:112](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/timeline/buildTimeline.ts#L112)).

## Async pipeline

The API does not execute Admin jobs inline. Ingestion, clustering and graph resolution each expose
a BullMQ queue; the Admin trigger and the scheduled tick enqueue the same job path. Ingestion uses
the connector id as the BullMQ job id, making a repeated trigger a no-op while that connector is
queued or running ([backend/src/ingestion/queue.ts:41](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/ingestion/queue.ts#L41)).
Clustering and graph resolution use one constant run id for the same property
([backend/src/clustering/queue.ts:23](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/clustering/queue.ts#L23),
[backend/src/graph/queue.ts:16](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/graph/queue.ts#L16)).

The native worker owns all three schedules in one process (`:00/:15/:30/:45` ingestion, `:05`
clustering and `:20` graph resolution), with one worker per queue and concurrency 1
([backend/src/worker.ts:41](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/worker.ts#L41)). Redis transports the work; Postgres
holds the durable [IngestionRun](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/entities/IngestionRun.ts#L11),
[ClusteringRun](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/entities/ClusteringRun.ts#L14) and
[EntityResolutionRun](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/entities/EntityResolutionRun.ts#L10) rows that the Admin
console reads from its database queries ([dashboard route](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/routes/dashboard.ts#L247))
even when the worker is stopped. This is why a queue is justified: request latency,
provider pacing and retries belong to the worker, while the API can answer `202 {status:"accepted"}`
and remain responsive. It is also why the worker is not a separate Compose service: ADR-0015 keeps
the application process native for the course demo ([docs/adr/0015-local-demo-compose-deps-seed.md](../adr/0015-local-demo-compose-deps-seed.md)).

`runConnector` is the single ingestion seam and applies canonical URL identity before insert or
enrichment ([backend/src/ingestion/runConnector.ts:33](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/ingestion/runConnector.ts#L33)).
[`runClustering`](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/clustering/runClustering.ts#L385),
[`runGeneration`](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/runGeneration.ts#L357) and
[`runEntityResolution`](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/graph/runEntityResolution.ts#L387) are the corresponding
write seams.

## Data model and consistency

The model is evidence-centred rather than user-centred. A Publisher produces Articles; clustering
adds a StoryAssignment whose status controls visibility. A GenerationRun points at an immutable
EvidenceSet, and each AnalysisClaim points to evidence IDs in that set. The final reader path
checks the frozen rows again before displaying claims ([backend/src/generation/runGeneration.ts:421](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/runGeneration.ts#L421)).

Evidence selection is deterministic: accepted membership, non-empty analysis text, vector rank,
publisher bounds, near-duplicate collapse and stable tie-breakers. The exact snapshots and their
provenance are hashed with SHA-256 ([backend/src/generation/evidence.ts:52](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/evidence.ts#L52)).
Reuse therefore requires the same Story, Lens, prompt version, provider, model and evidence hash
([backend/src/generation/runGeneration.ts:116](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/runGeneration.ts#L116)); a
changed Article or provider cannot silently inherit an old answer.

Postgres is the graph store. ADR-0019 rejects a graph database because recursive CTEs, foreign keys
and transactional writes already provide the bounded read picture and Article-cited edges this
course scope needs ([docs/adr/0019-knowledge-graph-gkg-bounded.md](../adr/0019-knowledge-graph-gkg-bounded.md)).
The graph write pass is `runEntityResolution`; the read pass is `loadGraphView`, which uses one
`REPEATABLE READ` snapshot for its bounded statements ([backend/src/graph/loadGraphView.ts:189](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/graph/loadGraphView.ts#L189)).
Clustering assignment and merge paths lock the rows they score with `SELECT ... FOR UPDATE`
([backend/src/clustering/runClustering.ts:182](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/clustering/runClustering.ts#L182)).

## Caching and external boundaries

External systems sit behind ports and adapters: `SynthesisProvider`, `EmbeddingProvider` and
`MarketProvider`, each with an environment-selected OpenAI-compatible/Tiingo implementation and a
deterministic Mock. The selectors are [synthesis](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/synthesis/index.ts#L36),
[embeddings](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/embeddings/index.ts#L27) and [market](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/market/index.ts#L28);
provider/model identity is recorded in generated rows ([generation seam](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/runGeneration.ts#L357)).
See also [ADR-0025](../adr/0025-provider-architecture-openai-compatible-hosts.md).

There are three distinct cache mechanisms:

1. Generation reuse is a Postgres lookup on the EvidenceSet content hash, prompt version, Lens,
   provider and model. Identical concurrent requests share one in-memory promise in the single
   native API process ([backend/src/generation/runGeneration.ts:207](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/runGeneration.ts#L207)).
2. Market quotes are read through a Redis-backed `quoteResult()` seam with a TTL; a cached null
   means "this Ticker has no quote", while provider failure is not cached
   ([backend/src/market/index.ts:44](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/market/index.ts#L44)). Market Read prose has
   its own content-hash Redis key ([backend/src/market/marketRead.ts:195](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/market/marketRead.ts#L195)).
3. The Investor dashboard's `comparableStories()` register is a Redis read cache over a Postgres
   query, with a short TTL and an explicit invalidation. Postgres stays the source of truth: with
   Redis unavailable the route simply reads it directly.

The same boundary carries rate limits for auth and expensive endpoints through Redis when configured
([backend/src/middleware/rateLimit.ts:7](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/middleware/rateLimit.ts#L7)). Structured
request logging is emitted with request IDs at the Express boundary
([backend/src/app.ts:40](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/app.ts#L40)); queue and worker events use the same logger.

## Quality and trade-offs

Quality is measured at the seams and recorded in run rows: [connector discovery/insert/duplicate
counters](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/entities/IngestionRun.ts#L41), [clustering assignment/review/unclustered
counters](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/entities/ClusteringRun.ts#L38), and [entity promotion/merge/proposal/edge
counters](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/entities/EntityResolutionRun.ts#L34). Citation validation sits below the prompt, so a model cannot tune its way around the
claim invariant ([validation path](https://github.com/kohilsharma/tessera/blob/43ce581/backend/src/generation/runGeneration.ts#L421)). The deliberate ceilings are documented next to the code: one worker process at
concurrency 1, in-memory coalescing, and an O(n^2) near-duplicate comparison over one Story's small
candidate set. Each names its upgrade path if measured scale changes.

The architecture is therefore intentionally one application with clear seams: Postgres carries
durable relational and graph state, Redis carries queue/cache coordination, hosted providers carry
embedding and synthesis work, and every reader surface is a read of persisted evidence rather than
an invitation to recompute it.
