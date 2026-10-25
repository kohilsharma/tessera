> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# Tessera work plans

This directory is the spec. There are no GitHub issues, no epics and no tickets for
this body of work: what would have been a ticket is a checkbox in a chapter file
below, and what would have been an epic is the chapter itself.

Written 2026-09-07 from a review pass over the running application.

## How to use this

Work one chapter at a time, top to bottom. Tick the box in the file as you finish an
item, so a fresh session can see where you got to by reading the chapter rather than
by reading the diff.

- **One commit per chapter**, not per item. Message names the chapter.
- **No pushes.** Local commits only.
- When a chapter is finished, append its narrative to `docs/repo-state/` the way a
  ticket used to. That file is still how the next session learns what exists.
- Page size is **20** everywhere a list paginates, unless an item says otherwise.
- Both `backend/.env` and `backend/.env.example` are in scope and should stay in step.

## Authority

**This directory outranks the ADRs.** Several decisions recorded in `docs/adr/` were
overturned in the review that produced these plans. Where a chapter contradicts an
ADR, the chapter is right and the ADR is stale.

Each chapter names the ADRs it invalidates. Rewrite those in place at the end of the
chapter: keep the file and its number, replace the decision with the current one, and
add a line at the top saying what changed and when. Do not delete an ADR and do not
open a new numbered one for a reversal of an existing decision.

ADRs affected, by chapter:

| Chapter | Rewrites |
|---|---|
| 02 design | ADR-0031 (motion prohibition, typography), ADR-0030 (library stack now includes motion and recharts in anger) |
| 03 corpus | ADR-0033 (free-tier-only providers), ADR-0025 (synthesis host), ADR-0026 (recency window) |
| 04 reading | ADR-0022 (no article index), ADR-0027 / ADR-0034 (evidence id display), ADR-0002 (Brief composition) |
| 06 investor | ADR-0021 (ready-to-analyse definition), ADR-0036 (ticker attribution) |

## The corpus, measured

These numbers are from the live development database on 2026-09-07 and explain most of
what looked broken.

```
metadata_only   40,106 articles   0 clustered, 0 embedded
api_content        499 articles  61 clustered
feed_excerpt       180 articles   4 clustered
manual_fixture      32 articles  27 clustered
                --------------
                40,817 articles, 30 Stories

story assignments: 75 auto-accepted, 17 pending review, 40,725 unassigned
entity merge proposals outstanding: 724
publisher rows: 4,540
```

Clustering excludes `metadata_only`, so **679 articles are eligible, not 40,817**. The
GDELT DOC API returns no body and no snippet, so every row it discovers files as
`metadata_only` permanently. The firehose is graph fuel. It will never be reader fuel,
and no amount of clustering tuning changes that.

Of the 30 Stories, 12 are curated fixture Stories that are closed to clustering, and
before chapter 03 only 9 were inside the 72-hour recency window, so 21 Stories could
never accept another article.

**The way to get more Stories is more RSS connectors carrying real text.** That is the
only lever. Loosening the similarity threshold or dropping the two-publisher rule
would produce more Stories that mean less, and is explicitly not being done.

## Questions the code already answered

These came up in review, need no work, and are recorded here so they are not
re-investigated later.

**Rejecting a clustering review deletes nothing.** A review row is one pending article
to Story assignment. Reject writes a `rejected_story_assignments` row and nulls the
article's `storyId`, `status` and `score`. The article returns to unclustered, the
Story is untouched, and the pair is never proposed again.

**Refusing an entity merge deletes nothing either.** It writes an `entity_merge_refusals`
row keyed on normalized name and deletes the proposal. Both entities stand and keep
their edges. No article is affected.

**GDELT DOC is the article API.** There is no richer GDELT endpoint being declined. It
caps at 250 records with no paging, carries no body, and on this network is reached
over plaintext with a five second floor between requests.

**Article "analysis text" is not model output.** It is the publisher body ingestion
actually holds. "Text held" and "Terms Class" on the article page render real record
fields, not placeholders. The copy reads like boilerplate because it is static prose
per branch, which chapter 04 rewrites.

**Spaced repetition is fully implemented.** Canonical SM-2 with ease factor, interval,
due date and a review history table. A card does not come back inside one session
because SM-2's minimum interval is one day. Nothing is broken; the labels are wrong,
which chapter 04 fixes.

**Analysis is cached** in Postgres, keyed on story, lens, prompt version, provider,
model and evidence content hash, for every role. **Market read is cached** in Redis
with a one hour TTL. It only appears uncached because its cache key includes the live
price, which chapter 03 fixes.

## Decisions taken in review

The full set, so a later reader does not have to reconstruct them.

1. Plans live here as chaptered markdown, ticked in place, one commit per chapter.
2. No deadline. Sequenced by demo risk.
3. An IntelligenceBrief is built on a **Story** plus the generation it froze, never on
   a bag of articles.
4. There is an `/articles` index, restricted to articles in an accepted Story
   membership. The firehose stays invisible.
5. Citations stay visible everywhere but are labelled with **publisher and date**, not
   with the evidence id. No reader-facing text mentions `A1`.
6. `Story.lastUpdatedAt` is a real stored column, written when an assignment is
   accepted, and is the default sort on `/stories`.
7. Ready-to-analyse **ranks** by coverage balance rather than filtering on it.
8. Synthesis moves to DeepSeek on a paid key. Embeddings stay on NVIDIA.
9. The corpus shape is accepted. Grow it with RSS connectors, and widen the recency
   window to one week.
10. The motion prohibition is dropped.
11. The graph is remodelled, not just retuned.
12. The search timeline keeps lanes, collapsed by default.
13. Ticker attribution is title-first, then mention count, then alphabetical.
14. Ingestion runs get a real article linkage, with a migration.
15. Prompt versions get a read-only detail sheet and duplicate-as-new-version. No
    editing, because a version is immutable.
16. Accounts are self-editable. Deletion is a real cascading delete behind a typed
    confirmation.
17. Design scope is layout, type and motion. The six role palettes are left alone.
18. Every archetype gets a right rail, and index filters move into it.
19. The graph groups by **community**, with kind still carried by shape and colour.
20. Search query embeddings are cached by content hash.
21. Briefs built the old way are deleted rather than migrated.
22. Both a user and an admin can delete an account. Everything owned cascades. The
    last active admin cannot be deleted or deactivated by anyone.
23. Motion includes route transitions. No ambient decorative motion on reader surfaces.
24. Newsreader for titles and headings; the current family stays for body and UI.
25. Timeline is dropped as a navbar destination and stays reachable from search.
26. Existing articles get a null `ingestionRunId`. No backfill.

## Chapters

| # | File | What it does | Depends on |
|---|---|---|---|
| 01 | [shell.md](01-shell.md) | Navigation, accounts, deletion, the shared pagination control, seed teardown | nothing |
| 02 | [design.md](02-design.md) | `DESIGN.md` rewritten, type scale, the rail system, the motion vocabulary | 01 |
| 03 | [corpus.md](03-corpus.md) | Recency window, `lastUpdatedAt`, DeepSeek, embedding cache, market cache key, more feeds | nothing |
| 04 | [reading.md](04-reading.md) | Stories, Articles, Story detail, Article detail, Briefs, flashcards, citation labels | 02, 03 |
| 05 | [picture.md](05-picture.md) | One timeline component, the graph remodel | 02 |
| 06 | [investor.md](06-investor.md) | Watchlist, tickers, ready-to-analyse, panel order | 02, 03 |
| 07 | [admin.md](07-admin.md) | Connectors, run drill-down, pagination, prompt versions, database counts | 01, 02 |
| 08 | [architecture.md](08-architecture.md) | Market Read reuse, shared pickers, counted coverage, missing Records, Study refresh, independent Admin Publisher reads | 01-07 |

Chapters 03 and 01 are independent of everything and can be done in either order.
**Chapter 02 must come before 04, 05, 06 and 07**, because those four build pages into
the rail and the motion vocabulary, and doing them first means building them twice.

## Verification

The repo has no lint script. Do not claim lint passes.

```
cd backend  && npm test          # needs docker; ephemeral Postgres via Testcontainers
cd frontend && npm test          # vitest + jsdom + RTL
cd frontend && npm run build
```

`frontend/src/tokens.test.ts` reads `DESIGN.md` from the repo root and re-measures every
palette's contrast against §3. Chapter 02 rewrites other sections of that file, so run
the frontend suite after every `DESIGN.md` edit even when the edit looks cosmetic.

Migration timestamps are allocated per chapter so parallel work does not collide:

| Chapter | Reserved |
|---|---|
| 01 | `1755775000000` |
| 03 | `1755776000000` |
| 04 | `1755777000000`, `1755778000000` |
| 07 | `1755779000000` |
