"use client";

// Ported from frontend/src/components/timelineRegister.tsx (S01-11). Unchanged except that the URL state goes
// through next/navigation, as in listControls.tsx.
import { useId, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Bar, BarChart, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { LENS_LABELS, type Timeline, type TimelineEvent } from "@/api/client";
import { ArticleEntry, DateStamp, EntryLedger, FilterRegister } from "@/components/indexArchetype";
import { DateRangeFilter, SearchTermFilter } from "@/components/listControls";
import { EntryList } from "@/components/uiStates";

// CONTEXT.md "Timeline": a Story's reporting ordered over time with the analytical
// events that happened to it on the same axis (#64). Rendered here rather than in
// StoryDetail because the search timeline (#65) draws the same thing over a set of
// Articles drawn from many Stories — the backend seam takes a set rather than a query
// for that reason, and a second rendering of it would be the same drift on the other
// side of the wire.
//
// The four UI states stay the consumer's own, as with every other shared piece
// (uiStates.tsx): a Story register and a search route reach an empty timeline for
// different reasons and say so in different words.

// Shared with the search timeline (#65), which states the same period in the same words
// over a set drawn from many Stories.
export const PERIOD_LABELS: Record<Timeline["granularity"], string> = {
  hour: "per hour",
  day: "per day",
  week: "per week",
};

// One bucket's own name (#96), so a bar can say which span it stands for and not only how
// tall it is. Buckets are contiguous and equal (buildTimeline.ts), so the start names the
// whole span to a reader who has been told the granularity — which every drawing states.
// An hourly bucket is a span inside one day, so that one alone carries a time.
const PERIOD_NAMES: Record<Timeline["granularity"], (at: Date) => string> = {
  hour: (at) => at.toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }),
  day: (at) => at.toLocaleDateString(),
  week: (at) => `Week of ${at.toLocaleDateString()}`,
};

export function periodName(periodStart: string, granularity: Timeline["granularity"]) {
  return PERIOD_NAMES[granularity](new Date(periodStart));
}

// The x-axis' own spelling of a tick, which is shorter than a bucket's full name: an
// hourly axis ticks with the time inside its day, a weekly one with the week's Monday.
const TICK_FORMATS: Record<Timeline["granularity"], (at: Date) => string> = {
  hour: (at) => at.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric" }),
  day: (at) => at.toLocaleDateString(undefined, { month: "short", day: "numeric" }),
  week: (at) => at.toLocaleDateString(undefined, { month: "short", day: "numeric" }),
};

function tickLabel(periodStart: string, granularity: Timeline["granularity"]) {
  return TICK_FORMATS[granularity](new Date(periodStart));
}

// What a bucket *holds*, as against what it is named after: from its own start to the next
// one's, or to the end of the axis for the last. Half-open, so reporting published exactly
// on a boundary belongs to one period rather than to two. It sits here beside `periodName`
// because both are the same piece of knowledge — what one bucket on this axis means — and
// a page that had to work that out for itself would be deriving bucket semantics twice.
//
// The bucket is found by lookup rather than by arithmetic, so a `periodStart` from a
// different axis (a changed term, a changed filter, a hand-written link) matches nothing
// and yields no span, instead of silently landing on whichever bucket is nearby. Compared
// as instants, because the same instant arrives with milliseconds from the API and without
// them from a link someone typed.
export function periodSpan(
  buckets: Timeline["volume"],
  granularity: Timeline["granularity"],
  wanted: string,
): { start: string; name: string; from: number; to: number } | null {
  if (!wanted) return null;
  const index = buckets.findIndex((bucket) => Date.parse(bucket.periodStart) === Date.parse(wanted));
  if (index < 0) return null;
  const { periodStart } = buckets[index];
  const next = buckets[index + 1]?.periodStart;
  return {
    // The axis' own spelling of it, not the caller's: what came in may be the same instant
    // written differently, and it is this one that has to match a bucket to select it.
    start: periodStart,
    name: periodName(periodStart, granularity),
    from: Date.parse(periodStart),
    to: next ? Date.parse(next) : Infinity,
  };
}

// Which bucket an analytical event landed in, so it can be marked on the volume axis at
// the period it belongs to rather than at an instant the category axis cannot place.
// `null` for an event outside the drawn buckets — before the first, after the last, or in
// a gap a date range cut out — because a mark on the wrong period is a wrong claim.
export function eventBucket(
  periodStarts: string[],
  at: string,
): string | null {
  const when = Date.parse(at);
  const index = periodStarts.findIndex((start, i) => {
    const from = Date.parse(start);
    const to = i + 1 < periodStarts.length ? Date.parse(periodStarts[i + 1]) : Infinity;
    return when >= from && when < to;
  });
  return index >= 0 ? periodStarts[index] : null;
}

// The tooltip, stated as a component of its own because it is the one place a count
// becomes real text rather than a bar height (#96's complaint, kept honest in chapter 05):
// Recharts hands it `active` and `payload` at render time, and everything else is this
// drawing's own knowledge. Exported so a test can hold it to account — jsdom cannot
// measure a bar, and neither can a reader.
export function TimelineTooltip({
  active,
  payload,
  granularity,
}: {
  active?: boolean;
  payload?: { payload: { periodStart: string; count: number } }[];
  granularity: Timeline["granularity"];
}) {
  if (!active || !payload?.length) return null;
  const { periodStart, count } = payload[0].payload;
  return (
    <p className="timeline-tooltip">
      {periodName(periodStart, granularity)}: {count} report{count === 1 ? "" : "s"}
    </p>
  );
}

// The selection contract every drawing of the axis answers to, so the story view and the
// search view's lanes hand the chart the same thing: which buckets exist, at what
// granularity, which one is picked, and what picking one does. The caller owns the
// selection because it lives in the URL, so a narrowed axis is a link.
export type VolumePeriods = {
  periodStarts: string[];
  granularity: Timeline["granularity"];
  selected: string | null;
  onSelect: (periodStart: string) => void;
};

// Makes the bars the way in rather than a picture of it (#96), and makes what they
// measure visible (chapter 05 item 1): a y-axis, a tooltip naming the period and its
// count, and the selected period drawn in ink rather than only narrowing the list
// beneath. One component for both readings of an axis — a Story's own (#64) and the
// search view's whole set (#65) — drawn on Recharts `BarChart` because a charting
// library is what the counts, ticks and tooltips come from (DESIGN.md §9).
//
// The keyboard and screen-reader way in stays one radio per bucket, hidden beneath the
// drawing: the group is a single tab stop the arrow keys move inside, where sixty
// clickable bars would be sixty tab stops — and an axis runs to sixty buckets
// (MAX_BUCKETS). The selection itself is the caller's because it lives in the URL, so a
// narrowed axis is a link.
//
// `compact` is the lane drawing: no axes (the whole set's chart above a lane states the
// scale, and `yMax` keeps every lane on it, so a bar means the same count in each), at a
// reduced height. `events` are the analytical marks — EvidenceSet freezes and completed
// GenerationRuns — drawn as dashed rules through the period they landed in; the register
// beneath names each one in words, and the mark is what ties the row to the axis.
export function TimelineChart({
  periods,
  counts,
  label,
  events = [],
  height = 190,
  compact = false,
  yMax,
}: {
  periods: VolumePeriods;
  counts: number[];
  label: string;
  events?: TimelineEvent[];
  height?: number;
  compact?: boolean;
  yMax?: number;
}) {
  const { periodStarts, granularity, selected, onSelect } = periods;
  // One name per row, so the arrow keys walk this row's periods and never step into
  // the next lane's — every lane on the search timeline draws its own row of the same
  // buckets.
  const group = useId();
  // Which period the keyboard is on, so focus has somewhere visible to land: the radios
  // are hidden, and an invisible focus ring is a tab stop nobody can follow. The focused
  // bucket's bar takes the focus ink while the ring is on it.
  const [focused, setFocused] = useState<string | null>(null);

  const data = periodStarts.map((periodStart, index) => ({
    periodStart,
    count: counts[index],
  }));
  const marks = [
    ...new Set(events.map((event) => eventBucket(periodStarts, event.at)).filter((at): at is string => !!at)),
  ];

  // A bucket on the last tick of the axis for orientation; minWidth rather than width so
  // a short axis still fills its container and a sixty-bucket one scrolls inside its own
  // frame (DESIGN.md §6) instead of compressing into unreadability.
  const minWidth = Math.max(periodStarts.length * 26, 320);

  return (
    <>
      <div className={compact ? "timeline-chart timeline-chart--lane" : "timeline-chart"}>
        <div className="timeline-chart-scroll">
          <div className="timeline-chart-inner" style={{ minWidth }}>
            <ResponsiveContainer width="100%" height={height}>
              <BarChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: 0 }} barCategoryGap="18%">
                {!compact && (
                  <YAxis allowDecimals={false} width={30} domain={yMax !== undefined ? [0, yMax] : undefined} />
                )}
                <XAxis
                  dataKey="periodStart"
                  hide={compact}
                  tickFormatter={(periodStart: string) => tickLabel(periodStart, granularity)}
                  minTickGap={48}
                  interval="preserveStartEnd"
                  tickMargin={6}
                />
                <Tooltip
                  content={<TimelineTooltip granularity={granularity} />}
                  cursor={{ fill: "var(--paper2)" }}
                  isAnimationActive={false}
                />
                {marks.map((at) => (
                  <ReferenceLine key={at} x={at} stroke="var(--imply)" strokeDasharray="3 4" />
                ))}
                <Bar
                  dataKey="count"
                  isAnimationActive={false}
                  onClick={(datum: { payload?: { periodStart?: string }; periodStart?: string }) => {
                    const start = datum?.payload?.periodStart ?? datum?.periodStart;
                    if (start) onSelect(start);
                  }}
                >
                  {data.map(({ periodStart }) => (
                    <Cell
                      key={periodStart}
                      fill={periodStart === selected ? "var(--ink)" : "var(--left)"}
                      stroke={periodStart === focused ? "var(--focus)" : undefined}
                      strokeWidth={periodStart === focused ? 2 : undefined}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        {!compact && marks.length > 0 && (
          <p className="timeline-event-key">Dashed rules mark the analysis this axis has been through.</p>
        )}
      </div>
      <div className="a11y-only" role="radiogroup" aria-label={label}>
        {periodStarts.map((start, index) => (
          // A lull is selectable like any other period — "who was quiet that week" is a
          // question about the axis — so the name states the count even when it is 0.
          <label key={start}>
            <input
              type="radio"
              name={group}
              checked={selected === start}
              onChange={() => onSelect(start)}
              onFocus={() => setFocused(start)}
              onBlur={() => setFocused(null)}
            />
            <span>
              {periodName(start, granularity)}: {counts[index]} report{counts[index] === 1 ? "" : "s"}
            </span>
          </label>
        ))}
      </div>
    </>
  );
}

// An analytical event names itself and states its own facts in the register every
// other row uses. It has no record page of its own — an EvidenceSet is frozen inside
// a run, not browsable — so the row's name is a name and not a link.
function EventRow({ event }: { event: TimelineEvent }) {
  const [name, fact] =
    event.kind === "evidence_frozen"
      ? ["Evidence frozen", { term: "Articles", value: event.articleCount }]
      : ["Analysis completed", { term: "Lens", value: LENS_LABELS[event.lens] }];
  return (
    <li className="entry">
      <p className="entry-name">{name}</p>
      <EntryLedger meta={[fact, { term: "Recorded", value: <DateStamp iso={event.at} /> }]} />
    </li>
  );
}

// The story view's own reading of the shared axis. The period, and the from/to dates
// that narrow it, ride in the URL — the same mechanism the search view uses (#65) — so
// a narrowed timeline is a link, the back button steps out of it, and a value that no
// longer names a bucket on this axis heals to no selection rather than to whichever
// bucket is nearby (periodSpan).
export function TimelineRegister({ timeline }: { timeline: Timeline }) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const setSearchParams = (next: URLSearchParams) => router.push(next.size > 0 ? `${pathname}?${next}` : pathname, { scroll: false });
  const [articleQuery, setArticleQuery] = useState("");

  const period = searchParams.get("period") ?? "";
  const from = searchParams.get("from") ?? "";
  const to = searchParams.get("to") ?? "";

  const updateParam = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, value);
    else next.delete(key);
    setSearchParams(next);
  };

  // A day at a time, because a native date input speaks in days: a bucket belongs to a
  // day wherever its own start falls inside one, on every granularity. Lexical compare,
  // because both sides are ISO dates.
  const dayOf = (iso: string) => iso.slice(0, 10);
  const inRange = (iso: string) => (!from || dayOf(iso) >= from) && (!to || dayOf(iso) <= to);

  const buckets = timeline.volume.filter((bucket) => inRange(bucket.periodStart));
  const span = periodSpan(buckets, timeline.granularity, period);
  const selectPeriod = (periodStart: string) => updateParam("period", periodStart);
  const periods: VolumePeriods = {
    periodStarts: buckets.map((bucket) => bucket.periodStart),
    granularity: timeline.granularity,
    selected: span?.start ?? null,
    onSelect: selectPeriod,
  };

  const inSpan = (iso: string) =>
    !span || (Date.parse(iso) >= span.from && Date.parse(iso) < span.to);
  const needle = articleQuery.trim().toLowerCase();
  const points = timeline.points.filter((point) => inRange(point.publishedAt) && inSpan(point.publishedAt));
  const searched = needle
    ? points.filter(
        (point) =>
          point.title.toLowerCase().includes(needle) ||
          point.publisher.name.toLowerCase().includes(needle),
      )
    : points;
  const events = timeline.events.filter((event) => inRange(event.at));

  // One axis, reporting and events interleaved on it. ISO-8601 in UTC is what the API
  // sends, and it sorts lexically, so this needs no date parsing to order.
  const marks = [
    ...searched.map((point) => ({
      at: point.publishedAt,
      node: <ArticleEntry key={point.id} article={point} />,
    })),
    ...events.map((event) => ({ at: event.at, node: <EventRow key={event.id} event={event} /> })),
  ].sort((a, b) => a.at.localeCompare(b.at));

  return (
    <>
      {/* One line, plain: what the chart shows and what picking a bar does. */}
      <p className="record-prose">
        Reporting {PERIOD_LABELS[timeline.granularity]}, with the analysis this Story has been
        through on the same axis. Pick a bar to read one period on its own.
      </p>
      {/* Drawn only where there is reporting to draw: a set whose only marks are
          analytical events carries no volume at all (buildTimeline.ts empties it for
          exactly that case), and an empty ruled box would state a measurement of
          nothing. */}
      {timeline.volume.length > 0 && (
        <>
          <TimelineChart
            periods={periods}
            counts={buckets.map((bucket) => bucket.count)}
            label={`Reporting volume ${PERIOD_LABELS[timeline.granularity]} across ${buckets.length} periods${span ? `, narrowed to ${span.name}` : ""}.`}
            events={timeline.events}
          />
          <FilterRegister label="Narrow this timeline">
            <DateRangeFilter
              label="From"
              from={from}
              to={to}
              onChange={(key, value) => updateParam(key === "dateFrom" ? "from" : "to", value)}
            />
          </FilterRegister>
          {/* Says what picking a bar did, because the drawing keeps every bar — a sighted
              reader needs the way out named, since a radio cannot be un-picked by picking
              it again. */}
          {span && (
            <p className="timeline-period-note" role="status">
              Narrowed to {span.name}: {points.length} of{" "}
              {timeline.points.filter((point) => inRange(point.publishedAt)).length} report
              {points.length === 1 ? "" : "s"}.{" "}
              <button type="button" onClick={() => selectPeriod("")}>
                Show every period
              </button>
            </p>
          )}
        </>
      )}
      {/* The way to one article without scrubbing the chart: a title or publisher
          narrows the register below it, client-side, because every row is already on
          the page. */}
      <FilterRegister label="Search this Story's reporting">
        <SearchTermFilter value={articleQuery} onChange={setArticleQuery} placeholder="Search titles and publishers…" />
      </FilterRegister>
      <EntryList total={marks.length}>{marks.map((mark) => mark.node)}</EntryList>
    </>
  );
}
