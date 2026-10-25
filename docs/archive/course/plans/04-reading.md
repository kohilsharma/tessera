> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 04 — Reading surfaces

Stories, Articles, Story detail, Article detail, Briefs, flashcards, and how a citation
is labelled.

Depends on: 02 (the rail), 03 (`lastUpdatedAt`).
Reserved migration timestamps: `1755777000000`, `1755778000000`.
Rewrites: ADR-0022, ADR-0002, and the evidence-id display clause in ADR-0027 / ADR-0034.

---

## 1. Label citations by publisher and date

- [x] No reader-facing text anywhere contains `A1`.

Do this first. Six other items in this chapter and the next depend on the chip existing.

The evidence id stays in the data and stays as the anchor. It is what resolves a claim
back into its frozen EvidenceSet, and the invariant that no displayed claim lacks a valid
citation does not move. What changes is only the visible label.

`DESIGN.md` §8 currently specifies "Citation chip — mono, `A1 · Publisher`". Chapter 02
item 6 rewrites that to `Publisher · 4 Sep` in the UI face, with the id carried as a
`data-` attribute or in the link target. Implement it here.

Call sites to convert: the analysis register, flashcard answers, the market read
citations, and the graph's edge citations in chapter 05. Grep for the chip component
rather than for the string `A1`; the id itself is legitimately present in a lot of
backend code and must stay there.

**Check:** a frontend test rendering a claim with two citations and asserting the visible
text contains the publisher name and no `A1`, while the anchor still resolves.

---

## 2. Stop the prompt writing evidence ids into prose

- [x] Claim text never names an evidence id.

`EXCERPT_WORDING` in `backend/src/generation/prompt.ts` instructs the model, in as many
words, to write "reported by A1 and A2 but not present in the material available from A3"
into claim text. Flashcard questions are then written from claim text in
`flashcards/questions.ts`, so the ids propagate into study cards. This is prompt-authored
user-facing text, not a rendering choice.

The rule that wording enforces is correct and must survive: absence from an excerpt is not
absence from the reporting, so the model must never say a publisher omitted something.
Only the phrasing changes.

Rewrite the alternatives so the model describes the difference without naming ids:
"not found in the available excerpt", "present in some of the selected reporting and not
the rest", "a coverage difference within the selected evidence set". Cited support is
already carried structurally in the `citations` array, so nothing is lost.

Two things not to break while you are in there:

- `validate.ts`'s phrase check is the half that enforces the rule. Do not weaken it.
- The comment above `buildAnalysisPrompt` warns that `MockSynthesisProvider` reads
  evidence ids back out of the prompt by taking the first bracketed tokens it finds, so
  `[A1]` must still appear in the evidence block before any other bracket. The end-to-end
  Mock test in `tests/generation.test.ts` fails if that ordering drifts. Keep ids in the
  evidence block; remove them only from the instructions.

**Check:** `tests/generation.test.ts` still passes, plus a new assertion that no generated
claim body matches `/\bA\d+\b/`.

---

## 3. Fix the flashcard fallback

- [x] A failed synthesis call produces an error, not a deck of garbage.

This is what produced "What does source A1 report?". In
`backend/src/flashcards/search.ts`, when the model returns no usable `cards` array, the
code walks the evidence ids and emits, per row:

```
question: question || `What does source ${id} report?`
answer:   trimAnswer(answer || answers[i], length)
citations: [id]
```

The drop-guard above it only fires when there is a question or answer but no citation, so
an entirely empty row sails through and becomes a card. The comment explains the intent:
the untouched row's question, answer and citation are all ours and all name the one
evidence row. That reasoning is defensible for a single row the model skipped. It is
indefensible when the model returned nothing at all, which is what happens under a rate
limit, and it is what you saw.

Two changes:

1. **Rewrite the fallback question so it never names an id.** Use what the evidence row
   already carries: `What did ${publisherName} report on ${date}?`, or the article title
   as the prompt. `search.ts` has the reporting rows in hand, so the publisher and date
   are available without another query.
2. **Fail the whole deck when the model produced nothing usable.** If zero rows came back
   with a model-written question, that is a provider failure, not a partial result. Return
   an error the UI can state, the same way generation surfaces `provider_error`. Do not
   emit a deck of deterministic filler and let a student study it.

A deck where most rows are model-written and one fell back is fine and should still ship.
The distinction is between a gap and a total miss.

**Check:** a backend test with a stubbed provider returning `{}`, asserting the deck
generation errors rather than returning cards. A second with one missing row, asserting
the deck still returns and the fallback question contains no `A\d`.

---

## 4. Relabel the study controls

- [x] The deck controls say what they do.

Spaced repetition is fully implemented and correct. `flashcards/sm2.ts` is canonical SM-2,
`Flashcard` persists `repetitions`, `easeFactor`, `intervalDays`, `dueAt` and
`lastReviewedAt`, `deck.ts` locks the row `FOR UPDATE` on review and writes a
`flashcard_reviews` history row, and the deck query filters `dueAt <= now()`.

Two things confused the picture and both are labelling:

- The "Cards" and "Answer length" selects in `Study.tsx` are inputs to **deck generation**
  and have nothing to do with review scheduling. Move them under a heading that says so,
  or into the generation form, so they are not read as review settings.
- A card cannot come back inside a session because SM-2's minimum interval is one day
  (`FIRST_INTERVAL_DAYS = 1`), even at grade 0. That is correct behaviour and it should
  be stated, not hidden. After a review, say when the card is next due: "Next in 1 day",
  "Next in 6 days". A study surface that swallows a card silently reads as broken.

When the due deck is empty, the empty state should say when the next card falls due
rather than implying there is nothing to study. This is the "says what would be here"
state from `DESIGN.md` §8, and it is the case where it matters most.

Do not add a "review again now" override. It defeats the algorithm, and the whole point of
SM-2 is that the schedule is not the learner's to negotiate.

**Check:** a frontend test asserting the post-review view names the next due interval, and
one asserting the empty deck states the next due date.

---

## 5. Rebuild Briefs on Stories

- [x] A Brief is one Story plus the generation it froze.

`IntelligenceBrief` already has `generationRunId` pointing at a `GenerationRun`, and a
`GenerationRun` already belongs to a Story. So the Story linkage half-exists. What
contradicts the model is `brief_articles`, a join table pinning arbitrary Articles to a
Brief up to `articleCapacityLimit`, and the UI built on it.

That join is what let you add Articles to a Brief and is why the entity felt wrong. The
glossary has always said a Brief is built on a Story and freezes a generation.

Migration `1755777000000`:

- Add `storyId uuid not null` to `intelligence_briefs`, FK to `stories`.
- Delete existing Brief rows first. This was decided: they are demo rows built the old
  way, and inferring a Story from a bag of pinned Articles is lossy and can pick wrong.
  If you have a Brief you actually care about, migrate that one by hand before running
  this.
- Drop the `brief_articles` table and delete `backend/src/entities/BriefArticle.ts`.

**One thing to decide while you are here.** `articleCapacityLimit` is one of the fields
the course requires the owned entity to carry (title, note, category, timestamp,
capacity, cover image, owner). Once articles are no longer pinned, nothing governs it.
Do not drop the column: dropping a graded requirement to tidy a model is a bad trade.
Repurpose it as the cap on how many evidence rows the Brief's frozen generation may
carry, which is a real number with a real meaning, and relabel it in the UI accordingly.
If you would rather leave it inert, that is defensible too, but say so in the repo-state
entry rather than leaving a future reader to wonder.

Then:

- `backend/src/routes/briefs.ts` loses the attach and detach article endpoints and gains
  a Story on create.
- `BriefForm.tsx` picks a Story, not Articles. `seedBrief()` in `backend/src/seed.ts`
  builds the new shape.
- `BriefDetail.tsx` renders the Story, the frozen generation and its citations, with the
  rail carrying the coverage spectrum and the ledger.

Rewrite ADR-0002 in place to record the composition as it now is.

**Check:** the existing `Briefs.test.tsx` and `BriefForm.test.tsx` will fail hard. Rewrite
them rather than patching around them; they encode the old model.

---

## 6. Add the `/articles` index

- [x] There is a browsable article list, and the firehose stays out of it.

There is no article index today, by decision: ADR-0022 held that every public read path
joins through accepted Story membership, which makes unclustered articles invisible by
construction. That decision was made to keep 40,000 bodyless firehose rows off reader
surfaces, and that reasoning still holds completely.

The index is added **inside** the invariant, not around it. `/articles` lists only
articles that are in an accepted Story membership, using
`backend/src/lib/storyMembership.ts` like every other reader path. That is roughly 90
articles today and it grows with chapter 03's feeds. The firehose remains invisible.

- New route in `backend/src/routes/articles.ts`, paginated at 20 through `listQuery.ts`.
- Filters in the rail: publisher, publisher leaning, analysis text mode, date range.
- Sort by published date descending by default.
- Each row links to the existing `/articles/:id` record page.
- Nav entry from chapter 01 item 1 starts working here.

Rewrite ADR-0022 in place: the invariant is unchanged, the "no article index" conclusion
is not.

**Check:** a backend test asserting a `metadata_only` article with no Story never appears,
and one asserting an article whose only assignment is *pending* never appears either.
Pending is the case that will slip through if the join is written by hand instead of
through the shared predicate.

---

## 7. Story index

- [x] `/stories` filters on what a reader actually wants and states its attribution once.

`Stories.tsx` offers Category, sort field (first seen or title), sort direction, and a
"first seen from" date. Chapter 03 adds `lastUpdatedAt` as the default sort.

Add to the rail, alongside the existing filters:

- **Publisher leaning**, over the three-way axis. This is the "biasness" filter.
- **Publisher**, as a typeahead rather than a select. There are 4,540 publisher rows and
  a dropdown of that is the same mistake as the admin page in chapter 07.
- **Has analysis**, so a reader can find Stories already worth opening.

**The AllSides attribution prints once per page, not once per card.** It currently lives
inside `CoverageSpectrum` in `primitives.tsx`, which renders once per row, so a
twenty-row index prints the notice twenty times. Lift it out of the component and render
it once in the page footer, or once in the rail beneath the leaning filter. The
attribution requirement is that the rating is always displayed with its source named,
and a page-level notice satisfies that. Keep it on the story detail page too, where there
is only one spectrum anyway.

Story titles get display type from chapter 02 item 2.

**Check:** a frontend test asserting the attribution appears exactly once on a
multi-row index.

---

## 8. Story detail

- [x] The page is legible, searchable, and its prose does not read as machine-written.

Several separate problems on one page.

**The coverage list is buried.** `story.articles` renders inside the Timeline section, and
the plain list at the top of that section only appears when the timeline errors. So the
normal path shows articles under a heading about time. Give coverage its own section
above the timeline. The articles themselves are already `Link`s to `/articles/:id` and
always were.

**The Coverage ledger row is a dead number.** It renders a bare count. Make it link to
the coverage section, or drop it, but do not leave a number that looks clickable and is
not. That is what read as "articles aren't clickable".

**Add a search box inside the Story.** Filters the coverage list by title and publisher.
Client-side is fine; a Story's accepted membership is small by construction.

**Rewrite the timeline prose.** Currently:

> "Reporting {granularity}, with the analysis this Story has been through on the same
> axis. Tone is not shown: it arrives only on reporting the GDELT firehose also saw."

The second sentence explains an internal data-availability fact to a reader who never
asked. Cut it. One line, plain: what the chart shows and what clicking does. Chapter 05
rebuilds the chart itself.

**Move the rail content out of the column.** Coverage spectrum, ledger facts, market
panel and timeline summary go to the rail per chapter 02.

**Section order** becomes: coverage spectrum and ledger in the rail, then Coverage,
Analysis, Market intelligence, Timeline. Analysis currently renders *below* Market
intelligence, which is backwards: the market panel is a lens on the reporting, so the
reporting's analysis comes first. Chapter 06 owns the market panel's contents; this item
owns the order.

**Check:** a frontend test asserting Analysis precedes Market intelligence in the DOM, and
one asserting the in-story search narrows the coverage list.

---

## 9. Article detail

- [x] Rights and provenance say something specific.

The complaint was that "Text held" and "Terms Class" look like placeholders. They are not:
`ArticleDetail.tsx` renders the real `analysisTextMode` through a label map, and Terms
Class is a genuine three-branch conditional on the mode and the presence of
`analysisText`. And the article's "analysis text" is the publisher body ingestion holds,
not model output, which is worth stating on the page since it was not obvious.

The problem is that the copy is static prose per branch, so it reads like boilerplate
whatever the record says. Rewrite each branch to name the actual values: which rung on
the ladder this article sits at, what that means for what you can read here, which
publisher's terms class governs it, and whether the body was supplied by the feed or
fetched by extraction. Every one of those is a real field on the row.

Add a line saying the text is the publisher's own, not generated. One sentence.

Rail carries rights and provenance, the publisher card with its leaning and attribution,
and related stories.

**Check:** a frontend test per text mode asserting the copy differs and names the mode.

---

## 10. Generation refusal wording

- [x] "No reporting available to analyse" says why.

`runGeneration.ts` refuses when `selectEvidence` returns zero rows, and the message a
reader sees is "This Story has no reporting available to analyse". That is confusing on a
Story that visibly lists articles, which is exactly what you hit on the newest Story.

The real cause: evidence selection reads only **accepted** members, and a freshly
clustered Story's members are all still pending admin review. So the Story has reporting
and none of it is admitted yet.

Say that. "This Story's reporting is still awaiting review, so there is nothing admitted
to analyse yet." Distinguish it from the sibling refusal below it, which fires when there
are accepted members but fewer than `MIN_DISTINCT_PUBLISHERS` of them, and needs its own
wording: "Analysis needs reporting from at least two publishers; this Story has one."

Both are stated states, not errors. `DESIGN.md` §8 already has the vocabulary for this.

**Check:** backend tests for both refusal paths asserting distinct messages.

---

## Done when

- No reader-facing string in the app contains an evidence id.
- A rate-limited flashcard request errors instead of producing filler cards.
- Study says when a card is next due.
- A Brief is a Story plus a generation, `brief_articles` is gone, and the old rows with it.
- `/articles` exists and shows nothing that is not in an accepted Story membership.
- `/stories` filters on leaning and publisher, and prints the AllSides notice once.
- Story detail leads with coverage, has an in-story search, and puts analysis above market.
- Article detail's rights copy names the actual record values.
- Both generation refusals say which one they are.
- ADR-0022 and ADR-0002 rewritten in place.
- Both suites pass and `npm run build` succeeds.
- The narrative is appended to `docs/repo-state/`.
