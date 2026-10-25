> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 07 — Admin console

Connectors, run drill-down, the lists that are loading everything at once, prompt
versions, and a database counts panel.

Depends on: 01 (the shared pagination control, the confirm dialog), 02 (the rail).
Reserved migration timestamp: `1755779000000`.

---

## 1. Restrict connector creation to RSS

- [x] The create form offers RSS and nothing else.

`AdminDashboard.tsx` puts all four kinds in the select: `rss`, `gdelt_gkg`, `gdelt_doc`,
`readability`. Nothing restricts creation. But three of those four are not things an
operator creates:

- The GKG firehose and the DOC API are one connector each, seeded, with endpoints the seed
  owns and converges by name. A second one is a duplicate, not a new source.
- `readability` is not a source at all. It discovers nothing; its "endpoint" names the
  extraction pass rather than an address.

So the **create** form offers RSS only. The **edit** path keeps working for all kinds,
because an admin still needs to change a DOC query or disable the firehose, and `enabled`
is the one field the seed never reclaims. Removing edit would take away the only control
an operator has over the seeded connectors.

Enforce it on both sides. A frontend-only restriction is a suggestion.
`backend/src/routes/ingestion.ts` should refuse a create with a non-RSS kind, with a
message saying why rather than a bare validation error.

**Check:** a backend test asserting `POST` with `kind: "gdelt_doc"` is refused and `PATCH`
on an existing DOC connector still succeeds.

---

## 2. Relabel "feed supplies full text"

- [x] The checkbox says what it does.

`feedProvidesFullText` on `IngestionConnector` is read in exactly one place:
`isExtractionEligibleFeed` in `backend/src/ingestion/runConnector.ts`, and the SQL beneath
it. Its actual meaning is inverted from how it reads:

- `false` → this feed's articles get queued for the Readability extraction pass.
- `true` → never fetch this publisher's pages.

So the label states a fact about the feed while the effect is entirely "should Tessera
fetch the article page later". An operator reading the current label has no way to know
they are configuring a crawler.

Do not rename the column; it is referenced across ingestion and the seed. Change the UI:
present it as **"Fetch the full article page"**, bound to the inverse of the stored value,
with one line of help text saying that feeds carrying complete bodies should leave it off
and excerpt-only feeds should turn it on.

Keep the checkbox rendering only for `kind === "rss"`, which it already does, and keep the
backend nulling it for other kinds.

**Check:** a frontend test asserting the checkbox reflects the inverse of the stored field
in both directions. Getting this backwards silently is the whole risk of the item.

---

## 3. Link connector endpoints

- [x] An endpoint URL is clickable and opens in a new tab.

`AdminDashboard.tsx` renders `note={connector.endpoint}` as plain text.

Render an `http` or `https` endpoint as an anchor with `target="_blank"` and
`rel="noopener noreferrer"`. The `readability` connector's endpoint is
`internal:readability`, which is not an address, so it must stay plain text. Branch on the
scheme, not on the connector kind, so a future internal pseudo-endpoint behaves correctly
without another change here.

**Check:** a frontend test asserting the RSS endpoint is an anchor and
`internal:readability` is not.

---

## 4. Run drill-down

- [x] The numbers on a run are clickable and land on the rows they count.

This splits into a cheap half and an expensive half, and the expensive half is the reason
this chapter has a migration.

**Clustering: cheap, no migration.** `Story.clusteringRunId` already exists. Make the
`storiesCreated` count on a clustering run link to a filtered story list for that run. Add
a `clusteringRunId` filter to the stories route and reuse the existing paginated list.

**Ingestion: needs a migration.** `IngestionRun` carries counts only. `Article` has
`discoveredByConnectorId` and `createdAt` but **no `ingestionRunId`**, and there is no join
table. Worse, the counts are of two different things: `inserted` created rows, `enriched`
mutated rows that already existed. A timestamp-window query against
`discoveredByConnectorId` is wrong under concurrent runs and cannot find enriched rows at
all, since their `createdAt` predates the run. Do not approximate it.

Migration `1755779000000`:

- Add `ingestionRunId uuid null` to `articles`, FK to `ingestion_runs` with
  `ON DELETE SET NULL`. **Nullable and not backfilled.** All 40,817 existing rows keep a
  null, because no run record can honestly claim them. The UI must handle a run whose
  articles are unattributable, which is every run before this migration.
- Create `ingestion_run_enrichments (runId uuid, articleId uuid, primary key (runId, articleId))`,
  both FKs cascading. One row per article an enrichment sighting actually contributed
  something to.

Then write both in `runConnector.ts`, at the two points that already increment the
counters. Writing the linkage anywhere else risks the count and the list disagreeing,
which is worse than having neither.

The rule to hold: **a number that is clickable must land on exactly the rows it counted.**
If `inserted` says 12 and the drill-down shows 11, the console is lying in a new and more
convincing way than before.

Note that `ON DELETE SET NULL` on the article side means deleting a run orphans its
articles rather than deleting them. That is right. There is already a migration
(`PreserveIngestionRunsOnConnectorDelete`) establishing that runs outlive their connector,
and articles must outlive their run for the same reason.

**Check:** a backend test running one ingestion against a fixture, asserting the count and
the length of the drill-down list are equal, for both inserted and enriched.

---

## 5. Paginate the publishers list

- [x] The admin dashboard stops shipping 4,540 rows.

`backend/src/routes/dashboard.ts` loads **every** publisher with a per-row relation count
and no limit, serializes all of them, and `AdminDashboard.tsx` maps the whole array and
computes a max across it for the measure bars. There are 4,540 publisher rows. This is the
browser lag.

Server-side pagination through `backend/src/lib/listQuery.ts`, page size 20, and the
shared control from chapter 01.

Two things that will bite:

- The measure bars are currently sized relative to `Math.max(...allPublishers)`. Once the
  page only has 20 rows, that max is a max over the page, and bar lengths will change as
  you page. Return the corpus-wide max alongside the page and size against that, or the
  bars stop being comparable.
- A 4,540-row list needs a search box more than it needs paging. Add one, filtering by
  name server-side, in the rail.

While you are in that route, `promptTemplates` is also unbounded. That list is small today
so it is not urgent, but bound it in the same pass rather than leaving a second unbounded
query behind.

**Check:** a backend test asserting the route returns at most the page size, and that the
corpus-wide max is present in the payload.

---

## 6. Fix the story merge picker

- [x] Merging is possible for a Story that is not one of the 50 newest.

`adminRegisters.tsx` renders the merge picker as two bare `<select>` elements over
`MERGE_PICKER_STORIES = 50`, the newest Stories only. So a merge involving an older Story
cannot be expressed at all, which is a functional gap and not only a pagination one.

Replace both selects with a searchable picker: type to filter, results paginated
server-side through the stories route, with the selected Story shown as a chip. This is
the same control the publisher search in item 5 needs, so build one and use it twice.

The existing merge rules are not touched and must keep working: refused in either
direction for a Story in the Curated Corpus, refused for a Story merged into itself.
Surface both refusals as stated messages rather than letting the button fail silently.

Chapter 03 gave the survivor a `lastUpdatedAt`; confirm the merge sets it, since
membership genuinely changed.

**Check:** a frontend test selecting a Story that is not in the first page of results.

---

## 7. Prompt versions

- [x] A version opens into a readable detail sheet, and can be duplicated.

The mental model here does not match the entity, so read this before building anything.

**There is no prompt text.** A `PromptTemplate` is four tuning knobs: `tone`,
`claimCount` as a min and max, `lensEmphasis`, and `surfacedClaimTypes`. That is the whole
`params` object. Rows are immutable by design and the only mutation anywhere is
`PATCH .../:id { isCurrent: true }` to activate one. The UI renders a one-line
`tuningSummary` plus a create form.

So "click the prompt to view and edit it" resolves to:

- **View:** a detail sheet showing the four params in full, which version is current, when
  it was created, and how many GenerationRuns reference it. That last number is the useful
  one and it is not shown anywhere today.
- **Duplicate:** a control that prefills the create form from an existing version, so
  tuning is "start from what is running and change one thing" rather than retyping four
  fields.

**Do not add an edit.** Immutability is what makes a past GenerationRun's prompt version
resolve to the parameters that actually wrote it. An editable version silently rewrites
the provenance of every run that cites it. Tuning is creating a version; activating one is
the only change.

Do not add a free-text prompt body either. The boundary between what an admin tunes and
what the citation validator enforces is the reason the invariant holds, and a prose field
is how that boundary erodes. If you want it later it needs its own decision.

The existing parameter refusal at the boundary stays: params that could not produce a
publishable answer (a claim count under the floor, a surfaced set without `consensus`) are
refused on create rather than accepted and failed below the prompt.

**Check:** a frontend test asserting the sheet renders all four params and offers no edit
control, and that duplicate prefills the create form.

---

## 8. Database counts panel

- [x] The admin dashboard states what is actually in the corpus.

New register on the admin dashboard, because the numbers in `00-index.md` were only
discoverable by opening psql, and they explain most of what looks wrong about the product:

- Articles by analysis text mode: `metadata_only`, `feed_excerpt`, `api_content`,
  `licensed_full_text`, `manual_fixture`, each with how many are clustered.
- Stories: total, curated, and how many are inside the clustering recency window.
- Story assignments: auto-accepted, pending review, unassigned.
- Publishers, entities, entity edges, outstanding merge proposals. There are 724 of those
  right now and nothing on the dashboard says so.
- Users by role, active and inactive.

Two implementation notes. These are `COUNT(*)` over 40,000-row tables with grouping, so
put them behind the existing Redis cache with a short TTL rather than recomputing per
page load. And render them through the existing register vocabulary rather than inventing
a stats tile; `DESIGN.md` §10's don't about adding a number because a layout looked empty
does not apply here, but its don't about the generic dashboard look still does.

The counts that matter most are the ones that explain a surprise: how many articles can
never cluster, and how many Stories are outside the recency window. Label those two so
they read as answers rather than as trivia.

**Check:** a backend test asserting the panel's clustered-article count agrees with a
direct query, so the panel cannot drift into stating something false.

---

## Done when

- Connector creation offers RSS only, on both sides.
- The extraction checkbox reads as what it does and is bound to the inverse of the stored
  value.
- Endpoints link out, except the internal one.
- Every clickable count lands on exactly the rows it counted, and pre-migration runs say
  their articles are unattributable rather than showing a wrong list.
- Publishers paginate and are searchable, and the measure bars stay comparable across
  pages.
- A Story outside the newest 50 can be merged.
- Prompt versions open into a detail sheet and can be duplicated, and still cannot be
  edited.
- The counts panel exists and its numbers agree with the database.
- Backend suite passes, frontend suite and build pass.
- The narrative is appended to `docs/repo-state/`.

---

## Not in scope

Recorded so they are decisions rather than omissions.

- **Working the 724 outstanding entity merge proposals.** That queue is already paginated
  and functional; it is a data-entry job, not a code change.
- **Entity resolution runs.** Reviewed and found fine as they are.
- **Deleting orphaned cover images** left behind by chapter 01's account deletion. Known
  gap, no cleanup pass exists.
