> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 02 — Design

The rail, the type hierarchy on index pages, and motion.

Depends on: 01 (the pagination control moves into the rail on index pages).
No migration.

---

## Correction to the review

Two things I asserted while planning were wrong, and this chapter is smaller and safer
because of it. Read this before starting.

**There is already a display face, and there are three of them.** `DESIGN.md` §4
specifies one per theme: Instrument Serif for Newsroom, IBM Plex Sans 700 for Terminal,
Bricolage Grotesque 800 for Studio, all wired to `--font-display` and `--w-display` in
`frontend/src/tokens.css`. Story titles on the **detail** page already use it, at
`clamp(1.95rem, 4.5vw, 3.9rem)`.

So do **not** add Newsreader. A fourth family would break a three-face-per-theme system
that is already coherent, and would make Newsroom carry two serifs. The actual gap is
that `.entry-title` on index pages is `1.1rem` in the UI face with no display treatment
at all, which is why story titles look flat on `/stories` and characterful on
`/stories/:id`. That is item 2 below and it is a stylesheet change, not a font import.

**The rail is already specified and simply was never built.** `DESIGN.md` §6 says, at
widths above 1050px, "Record pages run a two-column grid, content at roughly two-thirds,
an evidence or role rail at one-third with a 360px minimum. The rail may stick." The
word "rail" appears zero times in `frontend/src/styles.css`. So §6 needs no rewriting;
it needs implementing, and widening from Record pages to the other archetypes.

What genuinely does need rewriting in `DESIGN.md` is §7 (motion), §8's citation chip,
§4's measurement rule, and one line in §10. Those are items 5 and 6.

`frontend/src/tokens.test.ts` parses `[data-theme="…"] { … }` blocks out of both
`tokens.css` and `DESIGN.md` and re-measures contrast. Editing §4, §7, §8 or §10 is safe
as long as no prose you add contains that selector pattern. Run the frontend suite after
every `DESIGN.md` edit regardless.

---

## 1. Build the rail

- [x] A two-column page grid exists, is shared, and behaves at every breakpoint.

Today there is one container, `.page-ground { max-width: 1600px }`, and inside it every
page is a single column capped by measure: `.record-prose` at 68ch, `.record-mast h1` at
22ch, `.record-dek` at 60ch. On a wide screen the ground is 1600px and the column is
about 680px, so everything to the right is empty. That is the wasted space.

Add a `Rail` layout to `frontend/src/components/`, plus the CSS in `styles.css`:

```
> 1050px    grid-template-columns: minmax(0, 1fr) minmax(360px, 34%)
            rail sticky at top, unless viewport height < 780px
<= 1050px   single column, rail content stacks after the content it supports
<= 560px    unchanged from today
```

The two rules already in the sheet that do something similar,
`.record-mast-body:has(.record-cover)` and `.form-cover`, are cover-image specific.
Leave them; they are not the rail and folding them in will break the mastheads.

What goes in the rail, by page. This is the content list the later chapters build
against, so get the slots right even if some are empty until then:

| Page | Rail carries |
|---|---|
| Story detail | Coverage spectrum, the ledger facts (first seen, last updated, publisher count), market panel for investors, timeline summary |
| Article detail | Rights and provenance, the publisher card with its leaning, related stories |
| `/stories`, `/articles`, `/search`, `/briefs` | Filters and the paging control |
| Graph, Neighbourhood | The name list and the search box, so the canvas takes the whole centre |
| Study | Deck settings and progress |

**Moving index filters into the rail is the single biggest win here.** Filters currently
sit above the list and push the first result halfway down the page on every index route.

Rules that still apply and are not negotiable: no page scrolls horizontally at any
width, hit targets stay at 44px or above, and navigation moves rather than disappearing.

**Check:** a frontend test that renders a Record page at a wide viewport and asserts
both columns are present, then at 1050px and asserts the rail content still renders in
document order after the main content.

---

## 2. Give index titles display type

- [x] Story and article titles on index pages carry the theme's display face.

`.entry-title` in `styles.css` is `font-size: 1.1rem` with no family override, so it
inherits `--font-ui`. Meanwhile `.index h1` and `.record-mast h1` both use
`var(--font-display)`.

Set `.entry-title` to `--font-display` with `--w-display`, raise it to around
`1.35rem`, and tighten the line height to about 1.25. Keep `max-width: 60ch` and keep
`overflow-wrap: anywhere`; long headlines from live feeds will break the grid otherwise.

Check all three themes before you commit. Instrument Serif at 1.35rem is a very
different weight of change from Bricolage Grotesque 800 at the same size, and Studio may
need a step less. This is exactly the kind of change that looks right in one palette and
wrong in the other two.

Do not add a new font family. See the correction above.

**Check:** by eye, in all three role themes, at `/stories` and `/articles`. There is no
meaningful automated check for this one; say so rather than inventing a snapshot test.

---

## 3. Build the motion vocabulary

- [x] Six named motions exist, are defined in one place, and are used everywhere.

`motion` is in `frontend/package.json` at `^13.2.0` with **zero imports anywhere in
`src/`**. The only movement in the whole application is three CSS keyframes: the login
retint, `registration-arrives`, and `study-spin`, plus `140ms ease` on some hovers.

Define the vocabulary in one module, `frontend/src/components/motion.ts`, exporting
variants rather than scattering inline transition objects:

| Name | Where | Shape |
|---|---|---|
| `enter` | A row, card or panel arriving | fade + 8px rise, 320ms, `cubic-bezier(.16,1,.3,1)` |
| `exit` | Something being removed | fade + 4px fall, 180ms |
| `reorder` | A list re-sorting or filtering | layout animation, 320ms, so a row can be followed |
| `expand` | Disclosure, lane opening, rail section | height + opacity, 240ms |
| `press` | Buttons, chips, entries | scale 0.98 on tap, 90ms |
| `count` | A number changing in a ledger or dashboard | tween the value, 600ms, no easing drama |

Keep the existing 140ms hover transitions in CSS. Do not move hover into JS; it works
and it costs nothing where it is.

`prefers-reduced-motion: reduce` collapses all six to instant. This is not optional and
it is not a nice-to-have. Wire it once, in the module, so no call site can forget it.

**Check:** a frontend test that sets `prefers-reduced-motion` and asserts a component
using `enter` renders at its final state immediately.

---

## 4. Route transitions

- [x] Navigating between pages animates rather than cutting.

Wrap the route outlet in `frontend/src/App.tsx` with `AnimatePresence` and a shared
page transition using `enter` and `exit` from item 3.

Three things to get right:

- The transition must not delay data. Content should animate in as it arrives, not after
  a fixed hold. A 320ms curtain in front of a 900ms query makes the app feel slower, not
  smoother.
- Scroll position resets to the top on a route change, and must do so before the enter
  animation rather than during it, or the page visibly jumps mid-motion.
- The header and the rail do not re-animate on every navigation. Only the main content
  region transitions. A navbar that fades on every click is the thing that makes an app
  feel cheap.

Ambient and decorative motion stays out of reader surfaces. That was decided.

**Check:** by eye. Navigate `/stories` to a story to `/graph` and back, and confirm the
header never moves.

---

## 5. Rewrite `DESIGN.md` §7

- [x] The motion section describes a vocabulary rather than a prohibition.

§7 currently reads "**Motion carries information or it doesn't ship.** An element that
appears should say where it came from; a list that reorders should let you follow a row.
No ambient drift, no parallax, no looping decoration."

That rule is withdrawn. Replace the section with:

- The six named motions from item 3, as a table with durations and easings.
- Route transitions, and the rule that the header and rail do not participate.
- The sign-in transition, kept exactly as it is. It is the best piece of motion in the
  product and nothing here changes it.
- The `prefers-reduced-motion` clause, kept verbatim.
- One remaining limit, which is not the old prohibition: ambient and decorative motion
  does not go on reader surfaces. The landing page is the exception.

Also update §10's don't, "Don't animate something that isn't telling the reader
anything", which is the same withdrawn rule in a shorter sentence. Replace it with a
don't about motion that fights the reader: nothing that delays content, nothing that
loops in the periphery of something being read.

Add a line at the top of the file recording that §7 was rewritten on 2026-09-07 and why.
Then rewrite `docs/adr/0031-bureau-retired-theme-by-role.md` in place, since that ADR is
where the prohibition originates. Keep the number, replace the decision, note what
changed.

**Check:** `cd frontend && npm test` still passes. The tokens test reads this file.

---

## 6. Rewrite the citation chip

- [x] `DESIGN.md` describes a citation labelled by publisher and date.

§8 currently specifies "**Citation chip** — mono, `A1 · Publisher`, always openable."
§4's measurement rule names "evidence ids (`A1`)" as the first example of what mono is
reserved for.

The evidence id stays in the markup as the anchor, because that is what makes a citation
resolvable back into the frozen EvidenceSet, and the invariant that no displayed claim
lacks a valid citation is untouched. What changes is the label a reader sees.

New chip: `Publisher · 4 Sep`, in the UI face, still openable, with the evidence id
carried as a `data-` attribute or the link target rather than as visible text. Mono stays
reserved for hashes, tickers, prices, indicator readouts, timestamps and run counts.

Chapter 04 does the implementation across analysis, flashcards and the graph. This item
is only the contract, so that the implementation has something to be correct against.

**Check:** part of chapter 04's checks. Nothing runnable here beyond the suite passing.

---

## 7. Update `DESIGN.md` §9 and ADR-0030

- [ ] The libraries section reflects what is now actually used.

§9 already names Base UI, Recharts, Cytoscape, Motion, Phosphor and TanStack Table, and
says "nothing is hand-rolled that a library does properly". That statement is currently
false in three places: the timelines are hand-rolled CSS bars, the dashboard measure bars
are hand-rolled, and Motion is unused. Recharts appears in exactly one component.

Chapters 02 and 05 make it true. Once they are done, update §9 to state where each
library is used rather than only which ones are approved, and rewrite ADR-0030 in place
to match.

Do this at the **end** of chapter 05, not now. Writing it before the timelines are
rebuilt just moves the false statement into an ADR.

**Check:** `grep` for hand-rolled bar CSS after chapter 05 and confirm the claim holds.

---

## Done when

- Every archetype has a working two-column layout above 1050px, and index filters are in
  the rail.
- Story titles on index pages carry display type in all three themes.
- Six named motions exist in one module, honour reduced-motion, and are used.
- Route transitions animate content without moving the header or delaying data.
- `DESIGN.md` §7, §8 and §10 are rewritten and ADR-0031 with them.
- `cd frontend && npm test` and `npm run build` both pass.
- The narrative is appended to `docs/repo-state/`.
