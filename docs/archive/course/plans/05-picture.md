> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 05 — Timeline and graph

One timeline component drawn with a real charting library, and the graph remodelled.

Depends on: 02 (the rail, the motion vocabulary).
No migration. Both halves are drawing changes over data that already exists.

---

## What is already there

Worth knowing before you start, because both halves have less backend work than they look.

**The timeline data is complete.** `backend/src/timeline/buildTimeline.ts` already returns
`from`, `to`, `granularity` (chosen from the span, hour, day or week), `points`, `events`
and `volume` as a number array, capped at 60 buckets. `toLanes()` already returns per-Story
volume arrays for the search view. Nothing about counts, periods or bucketing needs
building. The counts you could not see are in the payload; they are only rendered into a
hidden `aria-label`.

**The graph is already Cytoscape**, with `cytoscape-fcose` and `cytoscape-popper`
installed. `graphRegister.tsx` already sizes nodes by article share
(`mapData(share,0,1,16,44)`), sizes edges by weight, and gives each kind its own shape and
colour: person is an ellipse in `--proof-blue`, organization a rectangle in
`--proof-magenta`, location a diamond. So "use a library" and "vary size and colour" are
both already done, and doing them again is wasted work.

**`recharts` is installed and used in exactly one place**, the stacked coverage bar in
`primitives.tsx`. The timelines and the dashboard measure bars are hand-rolled CSS:
`<i style={{"--share": count/peak}}>` with `.timeline-period::after { height: calc(var(--share) * 100%) }`.

**Neighbourhood depth is fixed at 1 on purpose.** `NEIGHBOURHOOD_DEPTH = 1` in
`backend/src/graph/config.ts` is a hard constant, deliberately not an env knob, with the
same reasoning as `PROPOSAL_SAMPLE_ARTICLES`. It is not a bug and it is not thin data. If
you want depth 2, that is a real feature with a real cost (the neighbour set grows
multiplicatively and the bounded-picture guarantee goes with it), and it is out of scope
here. Leave the constant and make the page state the depth it drew, which it already does.

---

## 1. One timeline component, on Recharts

- [x] Both timelines are the same component, drawn with Recharts, and interactive.

Today there are two drawings from one data source. `TimelineRegister` calls
`TimelineVolume` **without** `periods`, so the story view renders `role="img"` and nothing
is clickable. `SearchTimeline.tsx` passes `periods`, so the search view is interactive and
narrows its lists through a `period` URL param. Counts appear in neither, only in
screen-reader text. There is no horizontal scroll, no zoom, no drag, and the axis is two
end labels.

Build one component in `frontend/src/components/timelineRegister.tsx` that both consume,
on Recharts `BarChart`:

- **Visible counts.** A y-axis, and a tooltip naming the period and its article count.
  This is the single biggest fix and it is nearly free once Recharts is drawing.
- **Click a bar to filter.** Selecting a period narrows the article list beneath to that
  period only. The search view already does exactly this through a URL param; use the same
  mechanism on the story view so both are bookmarkable and the back button works.
- **Selected state is visible on the chart**, not only in the list below. A filter you
  cannot see is a filter you forget you applied.
- **Analysis events on the same axis.** `toTimelineEvents` already returns EvidenceSet
  freezes and completed GenerationRuns. Draw them as reference lines or markers. Keeping
  them is the point of the section; a plain volume chart is a worse thing than what exists.
- **Horizontal scroll and a date range.** With `MAX_BUCKETS = 60` the chart can be wide.
  Wrap it in an `overflow-x: auto` container per `DESIGN.md` §6, and add from/to date
  inputs that narrow the range. Native `<input type="date">`, not a picker library.
- **A search box below the chart** filtering the article list by title and publisher, so a
  reader can reach an article without scrubbing the chart.

Recharts is responsive by default but needs an explicit height. Do not let the chart
collapse to zero inside a flex parent, which is the standard way this goes wrong.

Delete `.timeline-period` and its `::after` bar rule from `styles.css` once nothing uses
them. Leaving dead hand-rolled bar CSS beside a charting library is how the next person
concludes the library is optional.

**Check:** a frontend test that clicks a bar and asserts the article list narrowed and the
URL carries the period; and one asserting the tooltip or axis exposes a count as real
text, not only in `aria-label`.

---

## 2. Search timeline: collapsible lanes

- [x] The search view reads as one timeline until you open a lane.

`SearchTimeline.tsx` draws the shared axis once plus one bar row per Story lane, so a
search matching eight Stories draws nine things. That is what made the page feel busy.

Lanes stay, collapsed by default:

- **Collapsed:** one combined chart over all matching articles, using the component from
  item 1. This is the "just show a single timeline" state and it is what you see first.
- **Expanded:** the per-Story lanes appear beneath it, each one the same component at a
  reduced height, so parallel events still read as parallel when you want them to.
- Use the `expand` motion from chapter 02 item 3.
- The lane list paginates through chapter 01's shared control. A search matching thirty
  Stories must not draw thirty charts even when expanded.

`toLanes()` already returns what the expanded state needs. No backend change.

**Check:** a frontend test asserting exactly one chart renders on first paint, and that
expanding reveals the lanes.

---

## 3. Remodel the graph

- [x] Names are grouped by community, and the picture is readable.

Kind already drives shape and colour, so grouping by kind would only restate what the
shape says. Group by **community** instead: run a clustering pass over the edges so names
that co-occur end up together, and a cluster becomes visibly "one story's cast".

Cytoscape.js ships clustering algorithms in core, including `markovClustering()`. Confirm
it is exported in the pinned 3.33.1 before building on it; if it is not, `cytoscape-fcose`
supports compound parent nodes and you can group by a community computed in plain JS,
which is a small amount of code over an edge list this size.

- Each community becomes a compound parent, laid out by fcose.
- Kind keeps its shape and colour inside the community. Do not recolour by community as
  well; two encodings on one channel is how a graph stops meaning anything.
- Retune fcose for a 50-node graph: raise node repulsion, raise ideal edge length, and let
  it run more iterations. The current settings were tuned for a hairball.
- Labels render at readable size and hide below a zoom threshold rather than overlapping.
- Use the `enter` motion when the layout settles.

**Reduce the node cap from 60 to 50.** `GRAPH_VIEW_NODES` in
`backend/src/graph/config.ts` defaults to 60. Set the default to 50 and add it explicitly
to both env files. Note that this is the count of names drawn, not a character limit; the
60 in the code comment is "the graph is 60 names wide".

The page already states how much of the working set it drew. Keep that; it is the honest
part and it should survive the remodel.

**Check:** by eye at 50 nodes in all three themes, plus the existing `Graph.test.tsx`
still passing.

---

## 4. Search the graph

- [x] Names are searchable and a match highlights on the canvas.

There is no name search anywhere in `graphRegister.tsx`, `Graph.tsx` or
`EntityNeighbourhood.tsx`. This is the item you asked for most directly.

- Search box in the rail, above the name list.
- Typing filters the name list and **highlights the matching nodes on the canvas** at the
  same time. Highlight, not filter: removing non-matching nodes destroys the neighbourhood
  context that makes a match meaningful. Dim the rest, keep them drawn.
- Selecting a result pans and zooms to that node.
- Clear resets both.

The name list moves to the rail per chapter 02, and paginates through chapter 01's shared
control. Same treatment on the neighbourhood page's "Reported alongside" list, which is
also unpaginated today and is what left the right side of that page empty.

**Check:** a frontend test typing a partial name and asserting the list narrows and the
matching node carries a highlighted class.

---

## 5. Rewrite the graph prose

- [x] The paragraphs under the graph and the neighbourhood are a few plain lines.

Current text under the knowledge graph:

> "Drawn from the retained firehose — every report GDELT's Global Knowledge Graph has
> named an entity in over the last {retainedDays} days, together with Tessera's Curated
> Corpus. That is a wider and rougher body of reporting than the Stories and Briefs
> elsewhere in Tessera, so a name here will not always open onto a Story you can read.
> {graphRule} Open any name for its own neighbourhood, where every link shows the
> reporting it was observed in."

And under the neighbourhood:

> "Names reported alongside {canonicalName} in the retained firehose — GDELT's Global
> Knowledge Graph over the last {retainedDays} days, together with Tessera's Curated
> Corpus. {graphRule} Open a link to read those reports."

Two facts in there must survive, because they are honesty about the data rather than
padding: the graph is drawn from a wider and rougher corpus than the rest of the product,
and a name will not always open onto a readable Story. That second sentence is the whole
reason the graph is allowed to read the firehose at all.

Everything else goes. Cut the provenance recital, the promotion-floor rule, and the
instructions for how to click a link. Two sentences, maybe three. Say what you are looking
at and what it is drawn from, and stop.

Do the same to the graph's empty state and the search timeline's landing state, which are
written in the same register.

The `boundNote` and `graphRule` helpers can move into the rail as a small labelled fact
rather than being spliced into a paragraph. A count belongs in a ledger, not in prose.

**Check:** read them out loud. If a sentence explains an implementation detail to somebody
who did not ask, cut it.

---

## 6. Close out `DESIGN.md` §9 and ADR-0030

- [x] The libraries section states where each library is used, and it is true.

Deferred here from chapter 02 item 7. §9 claims "nothing is hand-rolled that a library
does properly". After items 1 and 3 that is nearly true; finish it by checking the
dashboard measure bars and `RegisterRow` measures, which are also hand-rolled CSS.

Either move them to Recharts or write down why a two-value bar does not warrant a chart.
Both are defensible. An unexamined hand-rolled bar sitting under a sentence saying nothing
is hand-rolled is not.

Then rewrite ADR-0030 in place to name where each library actually lives.

**Check:** `grep -n "\-\-share" frontend/src/styles.css` and account for every remaining hit.

---

## Done when

- One timeline component serves both views, shows counts, filters on click, scrolls, and
  takes a date range.
- The search view draws one chart until a lane is opened.
- The graph groups by community, caps at 50 names, and is legible in all three themes.
- Graph and neighbourhood both have a working name search that highlights on canvas.
- Both long lists paginate and sit in the rail.
- The three prose blocks are short and keep only the two honest facts.
- `DESIGN.md` §9 and ADR-0030 match reality.
- Frontend suite and build pass.
- The narrative is appended to `docs/repo-state/`.
