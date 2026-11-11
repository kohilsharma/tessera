"use client";

// Ported from frontend/src/pages/SearchTimeline.tsx (S01-11).
import { Suspense, useId } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { searchTimeline, type SearchTimelineLane, type TimelinePoint } from "@/api/client";
import { ArticleEntry, FilterRegister, IndexPage } from "@/components/indexArchetype";
import { PAGE_SIZE, CategoryFilter, DateRangeFilter, Pagination, SearchTermFilter, useListQueryParams } from "@/components/listControls";
import { useMotions } from "@/components/motion";
import { peakOf } from "@/components/scale";
import { PERIOD_LABELS, periodSpan, TimelineChart, type VolumePeriods } from "@/components/timelineRegister";
import { EmptyState, EntryList, PendingState, RetryableError } from "@/components/uiStates";

// #65: search anything, read it as a timeline. The fourth Index-archetype surface — same
// filter register, same entry rows — but what it draws is one axis over the whole match
// set, with the per-Story lanes behind a toggle (chapter 05 item 2): a search matching
// eight Stories drew nine bar rows, which is what made the page feel busy. Collapsed is
// the default — one chart, one list — and expanding reveals each Story's own lane beneath
// it, so coverage that ran at the same time still reads as parallel when a reader wants
// it to. Nothing here re-implements relevance or re-projects Articles onto an axis: the
// endpoint reuses the search ranking and the timeline seam (backend/src/routes/search.ts).
//
// Every lane is drawn against the *shared* axis' buckets and the shared axis' peak, so a
// bar in the same column in two lanes means the same week in both, at the same height for
// the same count. Lanes are ordered by when each Story's coverage began, which is the
// order the events themselves started in.
//
// #96 made it a destination of its own rather than a link off /search, which is why it has
// a landing state at all: an arrival with nothing typed has to say what the page draws.
// And the bars are the way in — pick one and the reading narrows to that period, so the
// question "who was covering this that week" is answered by pointing at the week. The
// selection narrows the *lists* only: the bars and the axis keep drawing the whole set,
// because an axis that shrank to its own selection would leave nothing to compare against
// and no way back.

// A page of lanes, which is a page of charts. Chapter 01's shared control pages through
// them, client-side over the lanes the payload already holds, at the product's one page
// size — no chapter item exempts this list, and lanes are collapsed by default, so a page
// of twenty is twenty headings rather than twenty drawings.

// One lane: the Story it belongs to, its reporting against the shared axis, and its own
// rows. The heading is a link, because a lane is a way into the Story — where its analysis
// and its own timeline live (#64).
//
// `whole` beside `points` because a narrowed lane must still state the coverage it has:
// "1 of 2" is a Story with two reports being read one period at a time, where a bare "1"
// is a Story with one report.
function Lane({
  lane,
  points,
  whole,
  peak,
  periods,
  narrowed,
}: {
  lane: SearchTimelineLane;
  points: TimelinePoint[];
  whole: number;
  peak: number;
  periods: VolumePeriods;
  narrowed: boolean;
}) {
  const headingId = useId();
  const periodLabel = PERIOD_LABELS[periods.granularity];
  return (
    <section className="timeline-lane" aria-labelledby={headingId}>
      <div className="timeline-lane-head">
        <h2 id={headingId}>
          <Link href={`/stories/${lane.story.id}`}>{lane.story.title}</Link>
        </h2>
        {/* The bars' quantity in words, because a bar row states a shape and nothing else
            (DESIGN.md's Redundant Signal Rule). A measurement, like every other register
            head's folio — the Story's own facts are stated on the Story. */}
        <p className="timeline-lane-folio">
          {narrowed ? `${points.length} of ${whole}` : whole} matching report{whole === 1 ? "" : "s"}
        </p>
      </div>
      {/* Drawn from the lane's own volume, which never narrows: these bars are how a reader
          picks a different period, so a narrowed lane keeps every one of them. Compact: no
          axes and the whole set's peak as the domain, so every lane means the same thing
          by the same height. */}
      <TimelineChart
        periods={periods}
        counts={lane.volume}
        label={`${lane.story.title}: ${whole} matching report${whole === 1 ? "" : "s"} ${periodLabel}, on the same axis as every other Story here.`}
        height={90}
        compact
        yMax={peak}
      />
      {/* A lane with nothing in the selected period says so and stays. Dropping it would
          answer "who else was covering this" by hiding the Stories that were quiet, which
          is the one reading the lanes exist to make possible. */}
      {points.length === 0 ? (
        <p className="quiet-note">No matching reporting in this period.</p>
      ) : (
        <EntryList total={whole}>
          {points.map((point) => (
            <ArticleEntry key={point.id} article={point} />
          ))}
        </EntryList>
      )}
    </section>
  );
}

function SearchTimelineIndex() {
  // Same URL-as-state contract as /search, so the two readings of one query are one address
  // bar: "q" survives Clear filters here for the same reason it does there, and so does the
  // sort — this page has no sort control and the endpoint pins the axis to relevance, so the
  // param is carried rather than used: it is the sibling reading's, held for the trip back.
  // "ticker" is carried for the same reason, and enables the axis on its own (chapter 06
  // item 4): a Ticker-only URL switched over from /search must not dead-end here.
  const list = useListQueryParams(["q", "sort", "ticker"]);
  const q = list.get("q");
  const ticker = list.get("ticker");
  const lanesOpen = list.get("lanes") === "1";
  const motions = useMotions();

  const query = useQuery({
    queryKey: ["search-timeline", { q, ticker, category: list.category, dateFrom: list.dateFrom, dateTo: list.dateTo }],
    queryFn: () =>
      searchTimeline({
        q,
        ticker: ticker || undefined,
        category: list.category || undefined,
        dateFrom: list.dateFrom || undefined,
        dateTo: list.dateTo || undefined,
      }),
    enabled: q.trim().length > 0 || ticker.trim().length > 0,
  });

  const timeline = query.data;
  // The lanes share the whole set's peak, so a tall bar means the same count in every
  // lane on the page.
  const peak = peakOf(timeline?.volume.map((bucket) => bucket.count) ?? []);
  const granularity = timeline?.granularity ?? "day";
  const periodLabel = PERIOD_LABELS[granularity];
  const buckets = timeline?.volume ?? [];

  // The selected period rides in the URL, so a narrowed axis is a link like every other
  // state on this page. What that value means against the drawn buckets is the register's
  // knowledge, not the page's (timelineRegister.tsx): a value naming no bucket on this axis
  // — a changed term, a changed filter, a stale link — yields no span, so the page heals
  // itself rather than narrowing to whichever bucket happens to be nearby.
  const span = periodSpan(buckets, granularity, list.get("period"));
  const selectPeriod = (periodStart: string) => list.updateFilter("period", periodStart);
  const periods = {
    periodStarts: buckets.map((bucket) => bucket.periodStart),
    granularity,
    selected: span?.start ?? null,
    onSelect: selectPeriod,
  };

  const inSpan = (point: TimelinePoint) =>
    !span || (Date.parse(point.publishedAt) >= span.from && Date.parse(point.publishedAt) < span.to);
  const shown = timeline?.points.filter(inSpan) ?? [];

  // Lane paging over what the payload holds. Clamped rather than trusted, because a
  // narrower query can shrink the lane count below the page the reader was on, and a
  // filter change already deletes the `page` param.
  const lanes = timeline?.lanes ?? [];
  const totalPages = Math.max(1, Math.ceil(lanes.length / PAGE_SIZE));
  const page = Math.min(list.page, totalPages);
  const shownLanes = lanes.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  return (
    <IndexPage
      title="Timeline"
      // The way back to the ranked reading of the same query, carrying the query with it:
      // switching how you read a search should never mean typing it again.
      action={
        <Link className="index-switch" href={`/search${list.queryString ? `?${list.queryString}` : ""}`}>
          Read as a ranked list
        </Link>
      }
    >
      <FilterRegister label="Search and filter reporting on a timeline">
        <SearchTermFilter value={q} onChange={(value) => list.updateFilter("q", value)} />{" "}
        <CategoryFilter value={list.category} onChange={(value) => list.updateFilter("category", value)} />{" "}
        {/* The axis' own filter: it narrows what the timeline spans, not just which rows
            are listed under it. */}
        <DateRangeFilter
          label="Published from"
          from={list.dateFrom}
          to={list.dateTo}
          onChange={list.updateFilter}
        />
      </FilterRegister>

      {/* The same three empty states /search distinguishes — nothing asked for, a term
          that matched nothing, filters that excluded everything — plus a failed request,
          which says something different again. The first is a landing state rather than a
          prompt: a reader arriving from the nav has typed nothing and may never have seen
          this drawing, so it says what the page makes and where the term goes. */}
      {!q.trim() && !ticker.trim() && (
        <EmptyState>
          <p>
            A timeline lays the reporting that matches a term on one shared axis, one lane per
            Story, so coverage that ran at the same time reads as parallel rather than as one flat
            list. Pick a bar to read one period on its own.
          </p>
          <p>
            Type a term in <strong>Search</strong> above.
          </p>
          <Link href="/stories">Browse the Stories</Link>
        </EmptyState>
      )}
      {query.isPending && (q.trim() || ticker.trim()) && <PendingState>Laying the matches on a timeline…</PendingState>}
      {query.isError && (
        <RetryableError
          message={`Could not build this timeline: ${(query.error as Error).message}`}
          onRetry={() => query.refetch()}
          retrying={query.isFetching}
        />
      )}
      {timeline && timeline.points.length === 0 && (
        <EmptyState>
          <p>No reporting matches {q.trim() ? <>“{q}”</> : <>the Ticker {ticker}</>}, so there is nothing to put on an axis.</p>
          {list.hasFilters && (
            <button type="button" onClick={list.clearFilters}>
              Clear filters
            </button>
          )}
        </EmptyState>
      )}
      {timeline && timeline.points.length > 0 && (
        <>
          <p className="record-prose">
            Matching reporting {periodLabel} across {timeline.lanes.length}{" "}
            {timeline.lanes.length === 1 ? "Story" : "Stories"}, on the one axis below.{" "}
            {/* The cap is stated rather than hidden: an axis is a set and cannot page, so a
                broad query is answered with its most relevant matches — and the span is
                theirs too, not the whole match set's (see the endpoint). */}
            {timeline.total > timeline.points.length &&
              `Showing the ${timeline.points.length} most relevant of ${timeline.total} matches, so the axis spans those.`}
          </p>
          <TimelineChart
            periods={periods}
            counts={timeline.volume.map((bucket) => bucket.count)}
            label={`All matching reporting ${periodLabel} across ${timeline.volume.length} periods, at most ${peak} in one.`}
          />
          {/* Says what the bars did, because picking one changes the lists and not the
              drawing a sighted reader just clicked — and carries the way out, since a radio
              cannot be un-picked by picking it again. */}
          {span && (
            <p className="timeline-period-note" role="status">
              Narrowed to {span.name}: {shown.length} of {timeline.points.length} matching report
              {timeline.points.length === 1 ? "" : "s"}.{" "}
              <button type="button" onClick={() => selectPeriod("")}>
                Show every period
              </button>
            </p>
          )}
          {/* The lanes, behind the one control the page has besides its filters: the same
              matches per Story, each on its own lane of the same axis, opening with the
              `expand` motion and paging through chapter 01's shared control so a broad
              query is never thirty charts. The state rides in the URL like everything
              else on the page, so an expanded reading is a link too. */}
          <div className="timeline-lane-toggle">
            <button
              type="button"
              aria-expanded={lanesOpen}
              onClick={() => list.updateFilter("lanes", lanesOpen ? "" : "1")}
            >
              {lanesOpen ? "Hide the lanes" : "Show one lane per Story"}
            </button>
          </div>
          <AnimatePresence initial={false}>
            {lanesOpen ? (
              <motion.div key="lanes" {...motions.expand}>
                {shownLanes.map((lane) => {
                  const lanePoints = timeline.points.filter((point) => point.storyId === lane.story.id);
                  return (
                    <Lane
                      key={lane.story.id}
                      lane={lane}
                      points={span ? lanePoints.filter(inSpan) : lanePoints}
                      whole={lanePoints.length}
                      peak={peak}
                      periods={periods}
                      narrowed={Boolean(span)}
                    />
                  );
                })}
                <Pagination
                  envelope={{ page, pageSize: PAGE_SIZE, total: lanes.length, totalPages }}
                  onGoToPage={list.goToPage}
                />
              </motion.div>
            ) : (
              <EntryList key="list" total={timeline.points.length}>
                {shown.map((point) => (
                  <ArticleEntry key={point.id} article={point} />
                ))}
              </EntryList>
            )}
          </AnimatePresence>
        </>
      )}
    </IndexPage>
  );
}

// useSearchParams needs a boundary above it for the static build; the fallback is the page's own pending state.
export default function SearchTimelinePage() {
  return (
    <Suspense fallback={<main><PendingState>Laying the matches on a timeline…</PendingState></main>}>
      <SearchTimelineIndex />
    </Suspense>
  );
}
