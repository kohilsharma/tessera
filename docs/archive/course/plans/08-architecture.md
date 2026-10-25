> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 08 - Architecture improvements

Concentrate the behavior found in the 2026-10-17 architecture review, with the
small Study consistency bug beside it. The temporary HTML report is gone; the
source checks below preserve its findings.

Depends on: completed chapters 01-07. No migration, dependency or env change.
Chapter 08 is committed. The implementation agents tick this chapter as each
acceptance check passes.

The user authorized the worthwhile candidates together and delegated routine design
and test-seam choices. The interfaces and seams below are the agreed starting point;
there is no additional approval gate between these slices.

---

## 1. Market Read owns reuse before freezing

- [x] A repeated Market Read reuses the original frozen EvidenceSet without writing another one.

**Source check.** `routes/stories.ts` selects accepted reporting, builds the prompt
input and calls `freezeEvidence` before `generateMarketRead` checks Redis. A cache
hit therefore writes an unused EvidenceSet and returns the older set's id. Current
`marketRead.test.ts` calls the generator with the optional null id, so it cannot
catch this lifecycle bug. This is a persistence-order change, not a new generation
framework. ADR-0027 supplies the reuse-before-freeze precedent; Market Read retains
its own prompt, validation, cache TTL and market buckets.

**Interface choice.** Deepen the existing `generateMarketRead(storyId)` module.
It owns market data loading, accepted Article lookup, deterministic input
construction, provider/model identity, cache lookup, evidence freezing on a miss,
generation, validation and successful-result caching. The route owns HTTP auth and
Investor access, UUID validation, Story existence and status mapping; it does not
select Articles or decide when to freeze. Select at most eight accepted Articles
chronologically by `publishedAt`, with Article id breaking ties. Keep the current
900-character reporting limit.

Make `evidenceSetId` required in a successful Market Read. Reuse
`evidenceFromArticles` and `freezeEvidence`; use a new cache namespace for this
shape and treat cached values without a frozen identity and valid citation shape
as misses. Bump the key to `tessera:market-read:v2`; keep the existing prompt,
cache TTL, market buckets and failure-open cache behavior.

**Scope.** `backend/src/market/marketRead.ts`, its exports in `market/index.ts`,
`routes/stories.ts`, `tests/marketRead.test.ts`, and a focused HTTP lifecycle test
file (or the existing Story tests if their setup fits). Update type imports and
all generator callers; the current application caller is the Story route. The
public `POST /api/v1/stories/:id/market-read` response and refusal codes stay the
same. No frontend change is required for a non-null id in successful responses.

**Behavior and acceptance.**

- [x] A cache miss freezes the selected accepted Articles before synthesis; the successful response carries that set's id and matching citation details.
- [x] A repeated request returns the same Market Read without another provider call or EvidenceSet write.
- [x] A cache entry without a usable EvidenceSet id or valid citation details is regenerated; a cache-shape change uses a new namespace.
- [x] Existing market-bucket reuse, refusal status and error code, accepted-membership filtering, and HTTP status behavior remain intact.

**Test seam.** Exercise the production route with `createApp` and Supertest,
ephemeral Postgres, fake Redis and the Mock synthesis provider. Keep
`freezeEvidence` real. Seed accepted reporting and usable market data. On two
identical requests, assert the response identity and citations, one provider call,
and one EvidenceSet with the expected articles. Keep the cache-shape regression at
this same route seam; retain focused pure validation coverage.

**Limits.** Sequential reuse is the contract. Concurrent cache misses can still
write more than one valid Market Read. No latency claim is made.

---

## 2. One searchable picker behavior

- [x] Publisher filtering, Brief Story choice and Admin Story merge use the same keyboard and request behavior.

**Source check.** `PublisherTypeahead`, BriefForm's local `StoryPicker`, and
`SearchablePicker` repeat debounce, delayed blur and mouse-down handling. They
render listbox options without a shared combobox keyboard implementation. Base UI
is installed and provides Combobox. Admin merge already uses SearchablePicker
twice. The reader Publisher endpoint restricts results to accepted reporting and
caps at ten; it is not the Admin Publisher register's data source.

**Interface choice.** Deepen `SearchablePicker<T extends { id: string }>` in
`components/listControls.tsx` using the installed Base UI Combobox. Retain the
existing selected value, selection callback, label, description and paged lookup
interface. Add an explicit stable lookup query key so unrelated pickers cannot
share cache entries merely because labels match. Let the small domain adapters
choose minimum query length and their lookup/page policy: reader Publishers and
Brief Stories need a nonempty term and ten suggestions; merge Stories can open an
empty search and page through twenty results. Keep the existing More paging
behavior, resetting to page one when the search changes. A new search must not
request the old page before that reset or permit an older response to replace it.

The module owns input text, debounce, open/close, focus, keyboard selection,
clear, paging and pending/error/empty states. Callers retain domain filtering and
formatting. `PublisherTypeahead` becomes a small adapter to `getPublishers`; the
Brief Story adapter uses `getStories`. BriefForm keeps its existing `Field`
label/error/hint wiring and fixed Story display in edit mode, with the Story link
and no clear/change action. Avoid a configurable form module or another fetching
layer. Use Base UI's focus behavior rather than blur timers.

**Scope.** `frontend/src/components/listControls.tsx` and its tests;
`pages/BriefForm.tsx` and its form tests; merge callers in
`pages/adminRegisters.tsx`; Publisher callers in `pages/Stories.tsx` and
`pages/Articles.tsx`; picker styles only where Base UI markup needs them. The
lookup adapters can remain beside the existing callers. Invoke Impeccable before
editing these frontend files and use DESIGN.md/ADR-0030/0031 over the stale Bureau
brief. This is an interaction/accessibility repair, with the existing role tokens
and page layout retained.

**Behavior and acceptance.**

- [x] Arrow keys move the active option; Enter selects; Escape closes; Tab and pointer selection preserve expected focus without a delayed-blur race.
- [x] Clearing a selection restores a labeled search input; keyboard and pointer users can select again.
- [x] Loading, lookup failure with retry, no matches and populated results are stated accessibly. A failed request is not an empty result.
- [x] Server-filtered suggestions are not filtered a second time by Base UI; titles, Publisher names and counts remain visible as today.
- [x] Typing a new term resets pagination, stale responses cannot overwrite newer results, and repeated merge pickers keep independent selection.
- [x] Publisher selection still narrows the index and resets its page; merge search reaches older Stories; Brief creation submits the chosen Story; Brief edit cannot change it.
- [x] Input label, validation error and hint remain connected, including BriefForm's required Story field.

**Test seam.** Render the real picker with QueryClient and lookup fixtures, then
use userEvent through combobox/options/buttons. Cover keyboard, pointer, clear,
loading/failure/empty, debounce/search races and page reset. Add a proportionate
caller check for Publisher filtering, merge paging and Brief create/fixed edit.
Use fetch fixtures for caller tests, not mocks of the picker or its internal
hooks. Run a browser pass for focus, popup placement and keyboard selection in the
actual app through agent-browser; jsdom cannot establish visual placement.

**Follow-up regression (2026-10-18).** More had focus when an uncached page
removed that button during loading, leaving focus on the document body. Its
existing click handler now returns focus to the search input before advancing.
The rendered regression tabs to More, activates it with Enter, holds page two
pending, then selects its Story with ArrowDown/Enter without refocusing manually.
It failed before the fix. Picker/BriefForm checks passed (24 tests, 13.00 s), as
did focused Admin/Record merge checks (13 tests, 15.22 s). The frontend build
passed (Vite 14.91 s), retaining the existing chunk-size warning. The orchestrator
verified pointer activation of More against a delayed fixture API: input focus
survived uncached page-two loading, then ArrowDown/Enter selected its Story and
focused the clear button. Full suites were not repeated.

---

## 3. Coverage Spectrum accepts counts

- [x] Grouped coverage counts stay grouped through the shared Spectrum calculation.

**Source check.** Investor sector coverage expands SQL grouped counts with
`Array.from` into synthetic Article-shaped objects. Comparable Stories maps
one row per distinct eligible Publisher into the same Article shape. Story and
Brief readers pass real Articles. Classification and Blindspot rules already live
in `lib/coverageSpectrum.ts` and must stay there (ADR-0035).

**Interface choice.** Give the existing module a count-based entry point taking
`{ leaning: PublisherLeaning | null, count: number }[]`. It maps the five-point
rating through `leaningBandFor`, sums counts and applies the existing Blindspot
rules. Keep `buildCoverageSpectrum(articles)` as the real-Article adapter calling
that calculation with count one. Avoid an overloaded union of Article/count
shapes and avoid a counting-basis flag: the caller's query chooses what is counted.

**Scope.** `backend/src/lib/coverageSpectrum.ts`, `routes/dashboard.ts` sector
aggregation, `generation/evidence.ts` comparable-Story aggregation,
`tests/coverageSpectrum.test.ts` and focused existing dashboard/generation
assertions. Verify the real-Article callers in `routes/stories.ts` and
`routes/briefs.ts`; their output contracts do not change.

- [x] Sector/Story/Brief spectra still count Articles; comparable-Story spectra still count distinct eligible Publishers.
- [x] No caller reconstructs synthetic Articles or allocates one object per SQL count.
- [x] Equivalent grouped and Article inputs return the same literal expected result, including total and unrated.
- [x] Empty, fully unrated, all five ratings, 80% dominance and 50% rated-share boundaries retain current Blindspot behavior. Centre dominance is not a Blindspot.
- [x] Ready-to-analyse ordering, accepted-membership exclusion, cached ranking and AllSides attribution remain intact.

**Test seam.** The pure count calculation and Article adapter are public seams.
Use worked literal examples rather than recomputing their arithmetic in the test;
a large grouped count verifies the weighted behavior without fixture expansion.
Existing HTTP dashboard/comparable-Story tests must distinguish several Articles
from one Publisher from several distinct Publishers. Keep SQL membership and
eligibility assertions at their current HTTP seam. No generalized aggregation
library or new validation protocol for trusted SQL counts is needed.

---

## 4. Missing Records use the client's existing absence behavior

- [x] Missing Story, Article, Brief and Brief edit views state absence without Retry.

**Source check.** `api/client.ts` already throws status-bearing `ApiError` and has
`getJsonOrNull`, which returns null only for 404. `getStory`, `getArticle` and
`getBrief` still use `getJson`. Their only application callers are StoryDetail,
ArticleDetail, BriefDetail and BriefForm. They currently display RetryableError
for a missing Record. StoryDetail's comment saying errors have no status is stale.
The backend explicitly distinguishes another user's Brief (403) and an unknown
Brief (404); preserve both.

**Interface choice.** Change the three reads to return their existing Record type
or null through `getJsonOrNull`. The rendered callers handle pending, error,
missing and populated states in that order before reading Record properties.
A missing Record uses the existing EmptyState with a useful link to Stories,
Articles or My Briefs. For 403, use the existing non-retry error/refusal treatment
with the backend's message; 500/network errors keep RetryableError. Reuse status
on ApiError, not message parsing. No new Record module, result algebra or broad
client-file split. Brief edit must not render an empty create form for a missing
or inaccessible Brief.

**Scope.** `frontend/src/api/client.ts`, `pages/StoryDetail.tsx`,
`pages/ArticleDetail.tsx`, `pages/BriefDetail.tsx`, `pages/BriefForm.tsx`,
`pages/records.test.tsx` and existing Brief form tests. Remove the obsolete comments
and update typed fetch fixtures. Backend ownership/auth/rights semantics stay as
recorded in ADR-0002/0013/0027/0032; their existing tests are regression evidence.

- [x] Each Record's 404 renders an absence message and valid exit link with no Retry.
- [x] Brief edit's 404 renders absence, with no editable fields or save command.
- [x] Brief detail/edit 403 renders refused access without exposing owner content or offering Retry; no status is converted into 404.
- [x] A transient failure still retries and can recover to the populated view.
- [x] Successful records, Brief editing, fixed Story choice, cover handling and citation rendering continue to work.

**Test seam.** Render these four views with the existing fetch fixtures. Return
real Response statuses so the real client handles 404/403/500. Include recovery
through Retry and the Brief edit absence guard. Do not mock getJsonOrNull or
assert private error-conversion details. Keep existing successful-page assertions.

---

## 5. Study edits refresh both views

- [x] Editing a due Flashcard updates both its study prompt and full-deck row.

**Confirmed small bug.** ManagedCard save invokes `onSaved`, currently wired only
to `all.refetch()`. The due-card query is separately cached at `["flashcards"]`,
so it keeps the old question/answer. Review already invalidates that shared
prefix; delete and generation currently refresh both displayed queries.

Use the existing QueryClient invalidation of the Flashcard prefix for edit
success, in place of the full-deck-only refresh. Keep this a local Study change;
there is no reason to introduce a Study module or rewrite SM-2. Preserve failed
save error handling and the existing citations, due date and review behavior
(ADR-0034).

**Scope and seam.** `frontend/src/pages/Study.tsx` and its existing rendered Study
tests. Use one due card present in both HTTP fetch fixtures, edit question and
answer in the management row, save, and assert the due prompt/revealed answer and
full-deck row both show the server's updated values without navigation.

- [x] Successful edit refreshes both views, including other cached full-deck filters.
- [x] Failed edit leaves its error and does not claim a successful update; citations and schedule remain unchanged.

---

## 6. Admin Publisher register owns its read

- [x] Publisher search, paging and request failure are independent of the console's other reads.

**Source check and decision.** Publisher query/page are in AdminDashboard's query
key and passed to `/dashboard/admin`. A page turn repeats prompt, connector,
account and three run-history reads. A Publisher request failure shares the
whole-console error treatment. Corpus counts have a separate cache; no measured
latency benefit is claimed. Implement this lower-priority candidate because
independent loading/failure is useful behavior, not because the file is large.

The only production consumer is this app's client. Adjust this internal read
contract atomically: remove Publisher fields/params from the dashboard and move
them to the register route. Do not retain compatibility payloads for hypothetical
clients. This revises chapter 07's choice to ride a combined payload; its paging,
bar-scale and attribution requirements remain current. No ADR reversal is needed.

**Interface choice.** Add Admin-only `GET /api/v1/admin/publishers?q=&page=` returning
the existing `PublisherPage` shape, with its corpus-wide maximum and page size 20.
Move the existing Publisher count/page queries into this route, using shared
pagination and the existing Publisher serializer/leaning attribution. Keep the
remaining `/dashboard/admin` payload and query independent of Publisher search.
The register module owns its search, debounce, current page, query and four
states. AdminDashboard composes it without knowing its page/search details.

**Scope.** `backend/src/routes/dashboard.ts` (the router already mounts below
`/api/v1`, so another route here needs no new routing framework),
`backend/tests/dashboard.test.ts`, `frontend/src/api/client.ts`,
`frontend/src/pages/AdminDashboard.tsx`, the register in
`pages/adminRegisters.tsx` or a dedicated colocated Publisher register if that
keeps its actual ownership clearer, and `pages/dashboards.test.tsx`. Check all
getAdminDashboard calls and fixtures, including console counts/connector tests.
`DashboardShell` can keep handling the remaining console query.

- [x] Publisher search/page issue only the Publisher request; unrelated console controls remain mounted and keep their entered state.
- [x] Search resets to page one without an intermediate request for an old page; new results cannot be replaced by an older response.
- [x] Pending, failure with retry, empty and populated Publisher states belong to that register. A Publisher failure leaves other operator controls visible.
- [x] Counts still cover the Admin corpus, including unclustered reporting; sorting, ILIKE search, page validation, 20-row paging and corpus-wide bar scale remain correct.
- [x] Leaning marks retain their source and AllSides attribution. Unrated remains explicit.
- [x] The route rejects non-Admins, and run histories still read from Postgres with the worker stopped.
- [x] Connector mutations that currently refresh the console also invalidate the Publisher register where they previously refreshed its data. Keep this explicit and narrow.

**Test seams.** Through HTTP and ephemeral Postgres, check authorization, paging,
search, invalid page, corpus-wide scale and unclustered counts. Through the
rendered AdminDashboard and fetch fixtures, count requests after a Publisher page
turn/search and prove the dashboard endpoint is not fetched again. Fail only the
Publisher request, assert controls remain usable, and recover through local Retry.
Move existing Publisher payload assertions to the new route; preserve other
console assertions. The reader Publisher typeahead remains its own accepted-only,
ten-result lookup.

---

## Execution and ownership

Work in vertical slices: one failing behavior check, the smallest implementation,
then the next behavior. Typecheck and run the touched tests as changes settle.
Do not write the whole test suite first or mock internal collaborators to make a
chosen file arrangement pass.

Two tracks may run concurrently, with integration in this order:

| Track | Order | Owned files |
|---|---|---|
| Backend | 1 Market Read, then 3 Coverage | backend market/evidence/Story/dashboard code and backend tests |
| Frontend | 2 Pickers, then 4 Missing Records, then 5 Study | frontend listControls/BriefForm/Records/Study/client and frontend tests |
| Integration | 6 Admin Publisher, after both tracks finish | dashboard route/tests, frontend client/Admin registers/tests |

Sections 1 and 3 share `generation/evidence.ts`/Story-related code, so one backend
owner handles them sequentially. Sections 2 and 4 share BriefForm, so one frontend
owner handles them sequentially. Section 6 touches both tracks' client/dashboard
files and runs last. Owners report completed checks to the orchestrator; the
orchestrator integrates checklist updates, final narrative and the chapter commit.
Do not stage another agent's in-progress changes.

## Done when

- [x] The six slices above pass their behavioral acceptance checks, with the source regressions reproduced before their fixes.
- [x] Backend and frontend builds pass, with both full test suites run after integration. No lint claim: there is no lint script.
- [x] The initial fixture-backed browser checks covered the shared picker, Story and Brief 404s, Brief 403, and the independent Admin Publisher failure state. The later real browser E2E verified Student Flashcard edits in Due now and All cards, and Admin Publisher paging; successful retry recovery has no real browser pass.
- [x] Review the integrated diff through the local code-review skill. Resolve actionable regressions and report any remaining limitations.
- [x] Append the chapter narrative and measured verification to `docs/repo-state/phase-3.6-product-overhaul.md`; tick this chapter in place.
- [x] Complete final verification and record its remaining external limit.

## Final verification update (2026-10-18)

The later real-browser E2E pass against the local API and UI covered successful
Admin Publisher paging (page 2 of 2, 23 Publishers total), the shared Story
picker's keyboard paging, Article and Story navigation, Graph and Timeline, and
Student, Investor and Admin flows. The Student flow edited a Flashcard and
confirmed its updated values in Due now and All cards. See the local
browser E2E report: `docs/verification/architecture-e2e/report.md` (retained local verification record) for route-level
results and screenshots. Successful Publisher retry recovery still has no real
browser pass.

The native worker integration pass verified ingestion, clustering and graph
resolution triggers through the authenticated API (202), durable successful
run histories, and history reads after stopping the worker. Live smoke checks
passed for NVIDIA embeddings (1024 finite dimensions), Tiingo quote and daily
series (255 bars), 11 extraction feed/page checks plus a full run that raised
10/10 Articles to `api_content` (Readability suite: 102 passed, 1 skipped),
DeepSeek synthesis with citation validation, and the GDELT GKG window. The
GDELT DOC endpoint returned HTTP 429 on the original check and again after a
retry following a cooldown longer than four minutes. Both DOC-related failing
checks came from that same upstream response; this is an external availability
limit, not an application failure. See the local
provider connectivity report: `docs/verification/architecture-e2e/provider-connectivity.md` (retained local verification record)
and live smoke report: `docs/verification/architecture-e2e/live-smokes/live-smoke-report.md` (retained local verification record)
for details. The scratch browser and worker runs continued using Mock providers.

Retain the existing provider adapters, accepted-membership predicate, resolved
Ticker join, graph read seam and separate role dashboards. Generic Record/form/
generation frameworks, file-size splits, speculative caching layers, new provider
selection and any phase-ahead feature are outside this chapter.
