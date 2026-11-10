// Ported from frontend/src/components/indexArchetype.tsx (S01-08, S01-09).
import type { ReactNode } from "react";
import Link from "next/link";
import type { ArticleSummary } from "@/api/client";
import { Pagination, type PaginationEnvelope } from "@/components/listControls";
import { Rail } from "@/components/rail";
import { EntryList } from "@/components/uiStates";

// The Index archetype: a filter register above a ruled entry list above
// pagination. Defined here as a shared layout rather than as Stories markup,
// because Briefs and Search want the same one (#32) and three inventions of one
// layout is how a list vocabulary drifts.
//
// The four UI states stay the page's own choice (uiStates.tsx): Search's no-term
// state has no equivalent on Stories, so the archetype holds the frame and the
// entry, not the state machine.

// `action` is the one thing an index can offer besides its list — Briefs' "New
// Brief". It sits with the title rather than floating above the register,
// because the register is about narrowing what is already there.
//
// `rail` is the page's one-third column (chapter 02): filters and the paging
// control on an index, so the first result sits at the top of the content
// column rather than below a filter register. A page with no rail content yet
// (the timeline reading, until chapter 05) passes none and stays one column —
// an empty rail beside a full-width list is worse than no rail.
export function IndexPage({
  title,
  action,
  rail,
  children,
}: {
  title: string;
  action?: ReactNode;
  rail?: ReactNode;
  children: ReactNode;
}) {
  return (
    <main className="index">
      <div className="index-head">
        <h1>{title}</h1>
        {action}
      </div>
      {rail !== undefined ? <Rail aside={rail}>{children}</Rail> : children}
    </main>
  );
}

// The filter register: the page's filter, sort, and date-range pills read as one
// ruled band rather than loose form fields. A form because the controls are
// controls, named because a named form is a landmark a screen-reader user can
// jump to; `label` because what is being filtered differs per page.
export function FilterRegister({ label, children }: { label: string; children: ReactNode }) {
  return (
    <form className="filter-register" aria-label={label} onSubmit={(e) => e.preventDefault()}>
      {children}
    </form>
  );
}

// The list's populated frame and its pagination in one place, for the lists
// whose paging control sits under them — the Admin console's (chapter 02 moved
// the reader indexes' filters and paging into their rails, so they compose
// EntryList and Pagination themselves). EntryList alone is still right for a
// list with no pages — a Story's Articles.
export function EntryRegister({
  envelope,
  onGoToPage,
  children,
}: {
  envelope: PaginationEnvelope;
  onGoToPage: (page: number) => void;
  children: ReactNode;
}) {
  return (
    <>
      <EntryList total={envelope.total}>{children}</EntryList>
      <Pagination envelope={envelope} onGoToPage={onGoToPage} />
    </>
  );
}

// The ledger a register row carries: the prototype's pattern — monospace
// uppercase term over a weighted value — so provenance reads as provenance and
// not as prose. One definition, because the Dashboard archetype's rows carry the
// same ledger in the same geometry (#36); it lives here because `.entry-register`
// is this archetype's own CSS.
export function EntryLedger({ meta }: { meta: { term: string; value: ReactNode }[] }) {
  return (
    <dl className="entry-register">
      {meta.map(({ term, value }) => (
        <div key={term}>
          <dt>{term}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

// One entry in the register: the record's name, and the facts you scan a corpus
// by.
//
// `cover` is the plate a Brief's cover image sits on: passing it draws the plate,
// omitting it is a record type that has no cover (a Story, a search result). The
// node inside may render nothing — a Brief with no image, or one still fetching —
// and the row still holds its shape, which is the point of the plate.
//
// `action` is what can be done to this entry's membership of the list it is in —
// detaching an Article from a Brief (#34). Not what can be done to the record:
// the record's own actions live on its record page.
//
// `to` is a route inside Tessera, or an `http(s)` URL when the record it names has
// no page here — reporting the graph cites that belongs to no Story (#69), where the
// original at the Publisher is the only place to read it. Only those two schemes
// become an anchor; anything else stays a `Link`, so a stored value can never make
// this render a `javascript:` href.
export function Entry({
  to,
  title,
  cover,
  meta,
  action,
}: {
  to: string;
  title: string;
  cover?: ReactNode;
  meta: { term: string; value: ReactNode }[];
  action?: ReactNode;
}) {
  const external = to.startsWith("https://") || to.startsWith("http://");
  return (
    <li className="entry">
      {cover !== undefined && <div className="entry-cover">{cover}</div>}
      {external ? (
        <a className="entry-title" href={to} target="_blank" rel="noreferrer">
          {title}
        </a>
      ) : (
        <Link className="entry-title" href={to}>
          {title}
        </Link>
      )}
      <EntryLedger meta={meta} />
      {action && <div className="entry-action">{action}</div>}
    </li>
  );
}

// A date stated in a register row, machine-readable under the reader's own format.
// One definition because a register states dates the same way wherever it is drawn:
// the Article rows below, and the timeline's events and axis ends beside them (#64).
// `withTime` is for a span *inside* a day — an hourly axis stating the same date at
// both ends would name no span at all; a row keeps the date alone.
export function DateStamp({ iso, withTime = false }: { iso: string; withTime?: boolean }) {
  const at = new Date(iso);
  return (
    <time dateTime={iso}>
      {withTime ? at.toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }) : at.toLocaleDateString()}
    </time>
  );
}

// A corpus Article listed under the record that holds it — a Story's coverage
// (#33) or a Brief's attachments (#34). One definition because it is one row in
// both: the same provenance, in the same order, linking to the same record page.
// A search result is not this row — it carries its Story and its score, and
// belongs to the index that ranked it.
export function ArticleEntry({ article, action }: { article: ArticleSummary; action?: ReactNode }) {
  return (
    <Entry
      to={`/articles/${article.id}`}
      title={article.title}
      meta={[
        { term: "Publisher", value: article.publisher.name },
        { term: "Published", value: <DateStamp iso={article.publishedAt} /> },
      ]}
      action={action}
    />
  );
}
