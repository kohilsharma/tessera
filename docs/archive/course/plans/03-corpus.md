> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 03 — Corpus and providers

The recency window, `lastUpdatedAt`, DeepSeek, the two cache fixes, and more feeds.

This chapter is where "so many articles, so few stories" gets addressed, so read the
corpus numbers in `00-index.md` first. The short version: 40,106 of your 40,817 articles
are GDELT firehose rows with no body, they can never cluster, and nothing in this chapter
changes that. What this chapter does is stop the Stories you *do* have from freezing, and
make the pipeline cheaper and more honest to run.

Depends on: nothing.
Reserved migration timestamp: `1755776000000`.
Rewrites: ADR-0033, ADR-0025, ADR-0026's recency clause.

---

## 1. Widen the recency window to one week

- [x] A Story stays open to new reporting for seven days, not three.

`CLUSTERING_RECENCY_WINDOW_HOURS` defaults to 72 in `backend/src/clustering/config.ts`.
`nearestStory` in `runClustering.ts` filters candidate Stories on
`"lastSeenAt" >= $2`, so a Story that has not received a newer-published article in three
days is invisible to clustering and can never grow again.

On the current database that meant **only 9 of 30 Stories were reachable**. The other 21
were permanently frozen, which is why the story count only ever moved by new Stories
being seeded.

Change the default to 168 and set it explicitly in both `backend/.env` and
`backend/.env.example`, with a comment explaining that the window is what decides whether
an existing Story can still grow, not just a performance bound.

Leave `CLUSTERING_SIMILARITY_THRESHOLD` at 0.85 and leave the two-publisher no-singleton
rule alone. Both were deliberate and loosening them would manufacture Stories that mean
less. If you want more Stories, item 6 is the lever.

After the change, run clustering once by hand from the admin console and record what
moved. A run report showing more assignments into existing Stories is the evidence that
this worked; more Stories created is not.

**Check:** an existing clustering test with a Story last seen five days ago, asserting it
is now a candidate. If no such test exists, add one, because this is a one-constant change
whose effect is invisible without it.

---

## 2. Add `Story.lastUpdatedAt`

- [x] Stories carry a real update clock, and `/stories` sorts by it.

`Story` in `backend/src/entities/Story.ts` has `firstSeenAt`, `lastSeenAt` and
`createdAt`, and no update column. `lastSeenAt` is maintained as
`GREATEST(lastSeenAt, article.publishedAt)`, so it is a max over member **publish** dates,
not a record of when the Story changed. A backfilled older article moves nothing. That is
why there was no way to find what was new.

The `/stories` route serves `lastSeenAt` and `Stories.tsx` fetches it and then renders
only "First seen". Sort is restricted to `firstSeenAt | title`.

Migration `1755776000000`:

- Add `lastUpdatedAt timestamptz` to `stories`, nullable at first.
- Backfill it to `createdAt` for existing rows. Do not backfill from `lastSeenAt`; that
  would assert an update that never happened.
- Then set it not-null with a default of `now()`.

Write it in exactly one place: wherever a Story assignment transitions to accepted. That
is the definition agreed in review, and it means a *pending* assignment does not touch it,
a rejected pairing does not touch it, and a new generation does not touch it. An admin
story merge should set it on the survivor, since membership genuinely changed.

Then:

- Add `lastUpdatedAt` to the sort whitelist in `backend/src/routes/stories.ts` and make
  it the **default** sort, descending.
- Render it in `Stories.tsx` next to first seen. Two dates that mean different things
  need different labels: "First seen" and "Updated".
- On the story detail ledger, show both.

**Check:** a backend test that accepts an assignment and asserts `lastUpdatedAt` moved,
plus one asserting a pending assignment did not move it.

---

## 3. Move synthesis to DeepSeek

- [x] Generation runs against a paid DeepSeek key.

There is no Gemini-specific code in the synthesis path. `synthesis/index.ts` infers the
provider from the presence of a key, `OpenAICompatibleSynthesisProvider` enforces HTTPS
and an origin match against `SYNTHESIS_ALLOWED_ORIGIN`, then posts
`{model, messages, temperature, max_tokens, response_format}` to
`${base}/chat/completions`. `lib/openaiCompatible.ts` already names DeepSeek as an
intended host.

So this is three values, in both `backend/.env` and `backend/.env.example`:

```
SYNTHESIS_API_BASE=https://api.deepseek.com
SYNTHESIS_ALLOWED_ORIGIN=https://api.deepseek.com
SYNTHESIS_MODEL=deepseek-chat
```

plus the key. The one compatibility point to verify is `response_format: {"type":
"json_object"}`, which DeepSeek supports but which every prompt in this codebase depends
on, so confirm it before assuming the switch is clean.

**Embeddings stay on NVIDIA.** DeepSeek has no embedding endpoint. Do not change
`EMBEDDING_*`. Changing the embedding model changes the vector space and would require a
fresh volume and a full re-embed of the corpus, for nothing.

429 handling already exists and is good: `lib/openaiCompatible.ts` treats 429 as
retryable, makes five attempts, honours `Retry-After` and otherwise backs off at
`2^n * 500ms` with jitter. On exhaustion it throws and generation surfaces
`provider_error`. Do not add a Mock fallback here. Silently answering with fake synthesis
when the real provider is down is worse than failing.

The comment block above `SYNTHESIS_*` in both env files claims evidence text may only go
to a "paid, contractually no-training provider". That was never true of the free tiers
and is still not a contractual claim you can make about DeepSeek. Rewrite the comment to
say what is actually true: this is a non-commercial course build, the provider is chosen
on access and cost, and evidence text does leave the system.

Then rewrite `docs/adr/0033-provider-terms-access-and-cost.md` in place. Its decision was
"both providers are free tiers chosen on access and cost". Half of that is now false.
Keep the number, replace the decision, note the date and what changed. Update ADR-0025's
host list in the same pass.

**Check:** `SYNTHESIS_LIVE_SMOKE=1 npm test` runs the one live synthesis check. That is
the only thing that proves the switch works, since `vitest.config.ts` pins the
`SYNTHESIS_*` keys empty for every other run.

---

## 4. Cache query embeddings

- [x] A repeated search does not spend an embedding request.

This is the real rate-limit exposure and it is not the one that was suspected.

Clustering batches 32 texts per request (`CLUSTERING_EMBED_BATCH_SIZE`) and runs hourly at
`:05`, so at 40 requests a minute it can push 1,280 articles a minute and a large backlog
only makes the run slower, never wrong. Search is the problem:
`embedQueryOrNull` in `backend/src/lib/hybridSearch.ts` fires **one live embedding request
per query, uncached**, into the same 40/min bucket the worker is draining.

Cache it. `lib/cache.ts` already gives you `cacheGet` and `cacheSet`, and both no-op
safely when `REDIS_URL` is unset.

- Key on a SHA-256 of the query text plus the embedding model id. The model must be in
  the key, otherwise a provider change serves vectors from the wrong space.
- TTL long, a day or more. Query text to vector is a pure function; the only reason to
  expire it at all is to bound Redis.
- Keep `embedQueryOrNull`'s existing behaviour on failure. Degrading to lexical-only is
  right and the comment above it explains why. Do not cache a failure.

Add `SEARCH_EMBEDDING_CACHE_TTL_SECONDS` to both env files with a default of 86400.

**Check:** a backend test that searches the same phrase twice against a stubbed embedder
and asserts the embedder was called once.

---

## 5. Fix the market read cache key

- [x] A market read is served from cache instead of regenerating every minute.

The market read *is* cached, in Redis, at `tessera:market-read:v1:<hash>` with a one hour
TTL. It just almost never hits, and the reason is in `hashInput` in
`backend/src/market/marketRead.ts`:

```
createHash("sha256").update(JSON.stringify({ input, provider, model }))
```

`input` is the whole `MarketReadInput`, including `price`, `change`, `changePercent`,
`rsi14` and `volatility`. Quotes refresh every 60 seconds
(`MARKET_QUOTE_CACHE_TTL_SECONDS`), so the hash changes about once a minute and the cache
misses. Every reader who opens the page pays for a fresh model call.

Bucket the numeric inputs before hashing. Not before *prompting* — the read should still
describe the real numbers — only before hashing:

- `changePercent` rounded to the nearest 0.5
- `rsi14` rounded to the nearest 5
- `volatility` rounded to two significant figures
- `price` dropped from the hash entirely

The reasoning: a market read is a paragraph about what the reporting and the indicators
each show. A price moving 0.2 percent does not change that paragraph, and paying a model
call to re-derive the same sentences is waste. A move that crosses a bucket boundary is a
move worth a fresh read.

Leave the reporting side of the input in the hash unbucketed. New reporting genuinely
should invalidate a read.

Keep the refusal path exactly as it is. A refused read caches nothing, and the comment
explaining why is correct.

**Check:** a backend test that generates a read, nudges the price by 0.1 percent,
generates again, and asserts the synthesis provider was called once.

---

## 6. Add more RSS connectors

- [x] The clusterable corpus grows.

This is the only lever that produces more Stories. `SEED_RSS_FEEDS` in
`backend/src/seedData/corpus.ts` currently carries eleven feeds: NPR World, Ars Technica,
NASA, WSJ World, Krebs, BBC World, Guardian World, Al Jazeera, ScienceDaily, TechCrunch
and one more. Six of them have `feedProvidesFullText: false`, meaning extraction is
expected to fetch their pages.

Add feeds with two properties in mind:

- **Overlapping subject matter.** Clustering needs two articles from two distinct
  publishers about the same event. Eleven feeds across world news, space, security and
  consumer tech barely overlap, which is a second reason the story count is low.
  Four outlets all covering world news will produce more Stories than four outlets
  covering four different beats.
- **A spread of AllSides leanings.** Chapter 06 ranks Stories by coverage balance, and
  that ranking is meaningless if every publisher in the corpus is unrated or centre. Pick
  feeds from outlets AllSides actually rates, and check
  `backend/src/lib/publisherLeaning.ts` for which names are in the table before choosing.

Add them to `SEED_RSS_FEEDS`. The seed converges connector configuration by name and
never reclaims `enabled`, so re-seeding an existing database picks up new feeds without
disturbing anything an admin turned off.

Set `feedProvidesFullText` honestly per feed. Getting it wrong in the `true` direction
means the feed's articles never get extracted and stay at `feed_excerpt`; getting it wrong
in the `false` direction means pointless page fetches. Check one item from each feed by
hand before deciding.

**Check:** `EXTRACTION_LIVE_SMOKE=1 npm test` after adding feeds. It does one page fetch
per extraction-eligible feed and takes about a minute, and it is the only thing that
proves a new feed's pages are actually reachable. Then run ingestion and clustering and
record the counts.

---

## Done when

- The recency window is 168 hours in both env files and a dormant Story is reachable again.
- `stories.lastUpdatedAt` exists, is written only on accepted assignment, and is the
  default sort on `/stories`, rendered beside first seen.
- Synthesis runs against DeepSeek, and `SYNTHESIS_LIVE_SMOKE=1` passes.
- A repeated search spends no embedding request.
- A market read survives a small price move.
- The feed list is longer, overlaps on subject, and spans more than one leaning.
- ADR-0033 and ADR-0025 are rewritten in place.
- `cd backend && npm test` passes.
- The narrative is appended to `docs/repo-state/`.
