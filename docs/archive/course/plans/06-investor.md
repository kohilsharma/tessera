> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 06 — Investor

The watchlist, ticker attribution, and what "ready to analyse" means.

Depends on: 02 (the rail), 03 (the market read cache key), 04 (panel order, citation chips).
No migration.
Rewrites: ADR-0021's ready-to-analyse clause, ADR-0036's ticker attribution clause.

Everything in chapters 01 through 05 applies to the investor role as well. This chapter
is only what is specific to it.

---

## 1. Fix ticker attribution

- [x] The ticker a Story shows is the one its reporting is actually about.

This is the "shows Google for an Apple story" bug and the cause is duller than it looked.
`backend/src/market/storyMarket.ts` joins GKG organization annotations over the **whole
document** to accepted Story members, to entities carrying a ticker, and then:

```
ORDER BY "canonicalName" ASC LIMIT 8
```

Alphabetical. `Alphabet` sorts before `Apple`. Nothing anywhere reads the title.

Three steps, in this order, because the first one is a single line and probably fixes most
of what you saw:

1. **Order by mention count descending.** Count the annotations per entity across the
   Story's accepted members and sort on that. A company named forty times outranks one
   named once. Alphabetical stays as the final tiebreak so the result is stable.
2. **Weight title matches above body matches.** Check whether the entity's canonical name
   or any of its aliases appears in a member Article's title, and sort those first. GKG
   annotations land on `metadata_only` rows where the title is essentially all there is,
   so title matching is viable here even though it would be weak elsewhere.
3. **Do not read the Story title.** A Story title is model-written at creation from member
   headlines and may name no company at all. Article titles are the reporting; the Story
   title is a label over it.

Keep `LIMIT 8`. The panel is a summary, not a register.

Note the shape of the ticker map in `backend/src/market/tickers.ts` before you change
anything: it is hand-curated, `normalizedName → ticker`, and deliberately keyed on the
names the firehose actually emits rather than on corporate identities, because reporting
says "Google" far more often than "Alphabet Inc". That decision is right and this item does
not touch it. What it means practically is that your alias check in step 2 should go
through the same normalization the map uses, not through a raw string compare.

Rewrite ADR-0036's attribution clause in place.

**Check:** a backend test with a Story whose members' titles name Apple and whose bodies
mention Google, asserting AAPL comes first.

---

## 2. Fold sectors into the watchlist

- [x] One block, not two.

`InvestorDashboard.tsx` renders three separate registers: the watchlist, a sectors list,
and ready-to-analyse. Sector rows already carry a "Track" button that adds to the
watchlist, so the second block exists only to be a source for the first.

Collapse it: the watchlist gets an "Add" control, and the sector list becomes the menu
behind it. Build the menu on `@base-ui-components/react`, already a dependency. The
standalone sectors register goes.

The sector measure bar currently in that block (each sector sized relative to the widest)
is real information and should not just be deleted. Move it onto the watchlist row for
sectors that are being tracked, where it says something about a thing the user chose to
follow rather than filling a page.

**Check:** a frontend test asserting there is one watchlist register and no standalone
sectors register, and that adding from the menu appends a row.

---

## 3. Make watchlist rows say something

- [x] A row carries information, not just a link.

Today a ticker row shows Type, Price and Day-percent, and a sector row is a link to
`/stories?category=`. That makes the watchlist a bookmark list.

Add per row, using data the backend already produces or can produce cheaply:

- **Ticker rows:** the quote (price, day change) as now, plus how many Stories in the
  corpus currently resolve to this ticker, and when the most recent one was updated.
  `lastUpdatedAt` from chapter 03 makes that second number meaningful.
- **Sector rows:** how many Stories in that category, how many have analysis, and the
  coverage-balance summary across them.

Every quote must carry the name of the provider that produced it. A simulated price from
the offline Mock must never render as though a market set it. That rule is not new and it
is not negotiable; check it survives the redesign of the row.

Do not add a stat tile because a row looked thin. `DESIGN.md` §10 has that as an explicit
don't and it is the correct instinct. Every number above answers a question an investor
would actually ask of a watchlist.

**Check:** a frontend test asserting a Mock-provided quote renders the provider name.

---

## 4. Make tickers clickable

- [x] A ticker in the watchlist opens the reporting behind it.

`to` is undefined for ticker rows in `InvestorDashboard.tsx`, so sector rows link and
ticker rows do not. That asymmetry is the whole complaint.

Point a ticker row at the search view, filtered to that ticker. Two pieces:

- **A ticker filter on search.** The search route gains a ticker parameter that narrows to
  Stories whose accepted members resolve to that ticker, reusing the join from item 1
  rather than writing a second one. Add it as a filter in the search rail alongside the
  others from chapter 04.
- **The watchlist row links to it.** `/search?ticker=AAPL`.

Reusing search rather than building a per-ticker page is deliberate: search already has
pagination, filters, the timeline and the four states, and a ticker page would be a second
place to maintain all of that.

**Check:** a backend test asserting the ticker filter returns only Stories with a matching
resolved organization, and excludes one whose only mention is on a pending member.

---

## 5. Rank ready-to-analyse by coverage balance

- [x] Balanced Stories come first, and the list never empties.

`comparableStories()` in `backend/src/generation/evidence.ts` filters on
`COUNT(DISTINCT publisherId) >= MIN_DISTINCT_PUBLISHERS` over accepted members that have
non-empty `analysisText` and a vector, re-checked after wire-copy collapse. There is no
leaning, bias or balance consideration anywhere in it, which is why it looked like it was
showing every Story.

**Rank, do not filter.** This was decided in review and the reason matters: publisher
leaning comes from AllSides, which rates nationally prominent outlets, and the curated
corpus publishers are invented and therefore unrated by definition. A strict balance filter
over a corpus where most publishers have no recorded side would empty the dashboard.

So:

- Compute the coverage spectrum per candidate Story through the existing
  `backend/src/lib/coverageSpectrum.ts`. Do not write a second spectrum calculation.
- Sort by how many distinct rated sides the Story has, descending, then by distinct
  publisher count, then by `lastUpdatedAt`.
- **State the composition on the row**, in words. "3 publishers, 2 rated, left and centre"
  is more useful than silent exclusion, and it tells an investor why a Story is ranked
  where it is.
- Name a blindspot where there is one. The vocabulary already exists in the glossary and
  in `DESIGN.md` §8: a coverage spectrum with effectively nothing from one side is called
  out in words, not left to be inferred from a bar.

The Redis cache on this query has a 30 second TTL and is invalidated by corpus writes.
Keep both. The ranking is computed inside the cached result, so it costs nothing per view.

Rewrite ADR-0021's ready-to-analyse clause in place.

**Check:** a backend test with three Stories, one balanced across two rated sides, one
single-sided, one entirely unrated, asserting the order and asserting all three still
appear.

---

## 6. Panel order and the market read

- [x] Analysis reads before market intelligence, and the read is served from cache.

Both are handled elsewhere and are listed here so the investor surface is not signed off
without them.

- **Order** is chapter 04 item 8. `StoryDetail.tsx` currently renders Market intelligence
  above Analysis. The market panel is a lens on the reporting, so the reporting's analysis
  comes first.
- **Caching** is chapter 03 item 5. The read was always cached; its key included the live
  price, so it missed about once a minute.

Verify both on this page before ticking, since this is where they are visible.

**Check:** open the same Story twice inside a minute and confirm the read is not
regenerated. The response carries enough to tell.

---

## Done when

- A Story shows the ticker its reporting is about, ordered by title match then mentions.
- There is one watchlist register with an add menu, and no standalone sectors block.
- Watchlist rows carry counts and freshness, and every quote names its provider.
- A ticker links through to search filtered by that ticker.
- Ready-to-analyse ranks by balance, states composition per row, and never empties.
- Analysis renders above market intelligence and the read is cached.
- ADR-0021 and ADR-0036 rewritten in place.
- Both suites pass.
- The narrative is appended to `docs/repo-state/`.
