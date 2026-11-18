"use client";

// Ported from frontend/src/components/listControls.tsx (S01-08, S01-09). Unchanged except that the URL state
// goes through next/navigation (a change pushes a new address, as setSearchParams did).
import { useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Combobox } from "@base-ui-components/react/combobox";
import type { FieldControlProps } from "@/components/formArchetype";
import pickerStyles from "./searchablePicker.module.css";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  getPublishers,
  isStoryCategory,
  STORY_CATEGORIES,
  type ListEnvelope,
  type StoryCategory,
  type ThemeFacet,
} from "@/api/client";

// URL search params double as the filter/sort/page state on every list page:
// shareable links, and back/forward behaves the way a reader expects. The names
// mirror the API's list contract (category, dateFrom, dateTo, sort, page) so
// there is one vocabulary from the address bar to the query.
//
// `preserveOnClear` is what "Clear filters" keeps: sort everywhere, plus the
// search term on /search — clearing filters there must not also clear the query.
//
// A write pushes a new address and scrolls to the top, unless it says otherwise: a
// reading inside one page (a Story's timeline, the Entity drawer) keeps its scroll,
// and the drawer replaces, so opening and closing it fills no back-button trail.
type Navigation = { replace?: boolean; scroll?: false };

export function useListQueryParams(preserveOnClear: readonly string[] = ["sort"]) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const setSearchParams = (next: URLSearchParams, { replace = false, scroll }: Navigation = {}) => {
    const url = next.size > 0 ? `${pathname}?${next}` : pathname;
    const navigate = replace ? router.replace : router.push;
    if (scroll === false) navigate(url, { scroll });
    else navigate(url);
  };

  const get = (key: string): string => searchParams.get(key) ?? "";

  const rawCategory = get("category");
  const category: StoryCategory | "" = isStoryCategory(rawCategory) ? rawCategory : "";
  const [sortField, rawSortDir] = get("sort").split(":");
  const sortDir: "asc" | "desc" = rawSortDir === "asc" ? "asc" : "desc";
  const dateFrom = get("dateFrom");
  const dateTo = get("dateTo");
  const page = Math.max(1, Number(get("page") || "1") || 1);

  function updateFilters(entries: Record<string, string>, navigation?: Navigation) {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(entries)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    // A narrower filter can shrink the result set below the current page, which
    // would otherwise land the reader on an empty page 4 of 2.
    next.delete("page");
    setSearchParams(next, navigation);
  }

  function updateFilter(key: string, value: string, navigation?: Navigation) {
    updateFilters({ [key]: value }, navigation);
  }

  function clearFilters() {
    const next = new URLSearchParams();
    for (const key of preserveOnClear) {
      const value = searchParams.get(key);
      if (value) next.set(key, value);
    }
    setSearchParams(next);
  }

  function goToPage(next: number) {
    const params = new URLSearchParams(searchParams);
    params.set("page", String(next));
    setSearchParams(params);
  }

  return {
    get,
    category,
    sortField,
    sortDir,
    dateFrom,
    dateTo,
    page,
    // The current state as a query string, so a page can hand the same query to a sibling
    // reading of it — /search and its timeline (#65) — rather than making the reader type
    // it twice. Passed whole, params the other reading ignores included: both accept the
    // same vocabulary, and dropping one here would silently lose a filter.
    queryString: searchParams.toString(),
    // Any param this hook's own controls can write, beyond the furniture (sort,
    // page) and whatever "Clear filters" was told to keep. Derived from the URL
    // rather than listed, so a page that adds a filter does not have to remember
    // to add it here too before its empty state tells the truth.
    hasFilters: [...searchParams.keys()].some(
      (key) => key !== "sort" && key !== "page" && !preserveOnClear.includes(key),
    ),
    updateFilter,
    updateFilters,
    clearFilters,
    goToPage,
  };
}

// Applied filters read differently from unapplied ones, and not by colour alone:
// `.filter-field--applied` fills the pill with ink and weights its value, so the
// distinction survives greyscale. Derived from the value the control already
// receives, so no page passes anything new.
//
// The register also holds two controls that never enter the applied state: sort,
// which always has a value and never narrows the result set, and Search's term,
// which is what the results are *of* rather than a filter on them — which is why
// clearing filters keeps it. Those wear a plain `.filter-field`.
const filterFieldClass = (applied: boolean) =>
  applied ? "filter-field filter-field--applied" : "filter-field";

// The term the results are *of*, rather than a filter on them — which is why it wears a plain
// pill and why clearing filters keeps it (above). One component because both readings of a
// search carry the same control: the ranked list and its timeline (#65). The placeholder is
// the caller's noun — the graph's rail searches names, not Articles.
export function SearchTermFilter({
  value,
  onChange,
  placeholder = "Search Articles…",
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}) {
  return (
    <label className="filter-field">
      Search{" "}
      <input
        type="search"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

export function CategoryFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className={filterFieldClass(Boolean(value))}>
      Category{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All</option>
        {STORY_CATEGORIES.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    </label>
  );
}

// The "biasness" filter, over the three-way axis the coverage spectrum paints —
// the five AllSides ratings collapse onto it server-side, so the control offers
// the bands rather than the ratings.
export function LeaningFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className={filterFieldClass(Boolean(value))}>
      Leaning{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Any</option>
        <option value="left">Left</option>
        <option value="centre">Centre</option>
        <option value="right">Right</option>
      </select>
    </label>
  );
}

// The Ticker filter (chapter 06 item 4): narrows a search to the reporting that
// resolves to one quoted company. Typed rather than selected — the vocabulary is
// the whole market — and upper-cased as typed, because a Ticker is a fixed
// identity and the reader's keyboard is not.
export function TickerFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className={filterFieldClass(Boolean(value))}>
      Ticker{" "}
      <input
        type="search"
        value={value}
        placeholder="e.g. AAPL"
        onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
    </label>
  );
}

// A labelled select for a filter the shared register does not define: the caller
// names it and lists its options, the pill and its applied state come from here.
export function FilterSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <label className={filterFieldClass(Boolean(value))}>
      {label}{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

// A checkbox as a pill: the applied state is the checked state, so the register
// says which way the filter cuts without a second control.
export function HasAnalysisFilter({ value, onChange }: { value: boolean; onChange: (value: boolean) => void }) {
  return (
    <label className={filterFieldClass(value)}>
      <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} /> Has analysis
    </label>
  );
}

// The Publisher filter, typed rather than scrolled: the corpus holds ~4,540
// publisher rows, and a select of that is the same mistake as an unbounded admin
// register. Suggestions come from the API's typeahead endpoint, which offers
// only publishers with accepted coverage and says how much each would narrow.
export function PublisherTypeahead({
  selected,
  onChange,
}: {
  selected: { id: string; name: string } | null;
  onChange: (next: { id: string; name: string } | null) => void;
}) {
  return <SearchablePicker<{ id: string; name: string; acceptedArticleCount?: number }>
    label="Publisher"
    lookupKey="reader-publishers"
    placeholder="Type a name..."
    minQueryLength={1}
    selected={selected}
    onSelected={onChange}
    fetchPage={async (q) => {
      const { items } = await getPublishers(q);
      return { items, page: 1, pageSize: 10, total: items.length, totalPages: 1 };
    }}
    describe={(publisher) => publisher.name}
    describeResult={(publisher) => `${publisher.name} · ${publisher.acceptedArticleCount} article${publisher.acceptedArticleCount === 1 ? "" : "s"}`}
  />;
}

// The Theme a neighbourhood is narrowed by (#69). Same pill as every other filter, and a
// filter is all a Theme ever is: ADR-0028 keeps Themes out of the graph as nodes, because ~48
// per Article makes theme-to-theme co-occurrence a complete graph that says nothing.
//
// The options come from the payload rather than from a constant — the vocabulary is 2,072
// GKG values and this is the head of the ones this name is actually reported under — and each
// carries its count, so a reader can see that picking one narrows a lot or a little before
// they pick it.
export function ThemeFacetFilter({
  value,
  facets,
  onChange,
}: {
  value: string;
  facets: ThemeFacet[];
  onChange: (value: string) => void;
}) {
  return (
    <label className={filterFieldClass(Boolean(value))}>
      Theme{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All themes</option>
        {facets.map(({ theme, articleCount }) => (
          <option key={theme} value={theme}>
            {theme} · {articleCount}
          </option>
        ))}
        {/* A facet arrived at by link may not be in this name's head of the vocabulary. Kept
            as an option so the control states the filter actually in force rather than
            silently reading as "All themes". */}
        {value && !facets.some((facet) => facet.theme === value) && <option value={value}>{value}</option>}
      </select>
    </label>
  );
}

// Sort shares the register's pill, but never its applied state — see
// filterFieldClass. The field and the direction are two controls because they are
// two decisions; `options` differ per page (a Story is first seen, a Brief is
// created, a result is relevant) but the control is one.
export function SortFieldFilter({
  value,
  options,
  onChange,
}: {
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <label className="filter-field">
      Sort by{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(({ value: option, label }) => (
          <option key={option} value={option}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function SortDirectionFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className="filter-field">
      Direction{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="desc">Descending</option>
        <option value="asc">Ascending</option>
      </select>
    </label>
  );
}

// `label` because the range means something different per page — Stories filter
// on when a Story was first seen, Briefs on when one was created.
export function DateRangeFilter({
  label,
  from,
  to,
  onChange,
}: {
  label: string;
  from: string;
  to: string;
  onChange: (key: "dateFrom" | "dateTo", value: string) => void;
}) {
  return (
    <>
      <label className={filterFieldClass(Boolean(from))}>
        {label}{" "}
        <input type="date" value={from} onChange={(e) => onChange("dateFrom", e.target.value)} />
      </label>{" "}
      <label className={filterFieldClass(Boolean(to))}>
        to <input type="date" value={to} onChange={(e) => onChange("dateTo", e.target.value)} />
      </label>
    </>
  );
}

// A typed fragment arrives at reading speed, and a request per keystroke is
// neither what the reader meant nor what an API wants. Debounced once for the
// publisher typeahead, the searchable picker (chapter 07) and the publishers
// register's search — the shared half of every "type to filter" control.
export function useDebounced(value: string, ms = 250): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

// Domain adapters choose lookup identity and page policy; this module owns the
// interaction and the request state shared by reader filters and Story choice.
export function SearchablePicker<T extends { id: string }>({
  label,
  lookupKey,
  placeholder = "Type to search...",
  selected,
  onSelected,
  fetchPage,
  describe,
  describeResult = describe,
  minQueryLength = 0,
  inputProps,
}: {
  label: string;
  lookupKey: string;
  placeholder?: string;
  selected: T | null;
  onSelected: (next: T | null) => void;
  fetchPage: (q: string, page: number) => Promise<ListEnvelope<T>>;
  describe: (item: T) => string;
  describeResult?: (item: T) => string;
  minQueryLength?: number;
  // A surrounding Field owns the visible label, validation error and hint.
  inputProps?: FieldControlProps;
}) {
  const generatedId = useId();
  const id = inputProps?.id ?? generatedId;
  const inputRef = useRef<HTMLInputElement>(null);
  const clearRef = useRef<HTMLButtonElement>(null);
  const focusTarget = useRef<"search" | "selection" | null>(null);
  const [text, setText] = useState("");
  const debounced = useDebounced(text);
  const [paging, setPaging] = useState({ term: "", page: 1 });
  // Derive the reset before a query can run, rather than requesting the old
  // page for a new term and resetting it in an effect afterward.
  const page = paging.term === debounced ? paging.page : 1;
  const [open, setOpen] = useState(false);
  const searchable = text === debounced && debounced.trim().length >= minQueryLength;
  const results = useQuery({
    queryKey: ["searchable-picker", lookupKey, debounced, page],
    queryFn: () => fetchPage(debounced, page),
    enabled: open && !selected && searchable,
  });
  useEffect(() => {
    if (focusTarget.current === "search" && !selected) inputRef.current?.focus();
    if (focusTarget.current === "selection" && selected) clearRef.current?.focus();
    focusTarget.current = null;
  }, [selected]);
  const items = searchable ? results.data?.items ?? [] : [];

  if (selected) return <div className="filter-field filter-field--applied">
    {inputProps ? <input {...inputProps} readOnly value={describe(selected)} /> : <span>{label}</span>}
    <button type="button" ref={clearRef} className="typeahead-clear" aria-label={`${label}: ${describe(selected)} - clear`} onClick={() => { focusTarget.current = "search"; onSelected(null); }}>
      {inputProps ? "Choose another" : `${describe(selected)} - clear`}
    </button>
  </div>;

  return <Combobox.Root<T>
    items={items}
    filter={null}
    inputValue={text}
    open={open}
    onOpenChange={setOpen}
    onInputValueChange={(value, details) => {
      if (details.reason === "input-change" || details.reason === "input-clear") {
        setText(value);
        setPaging({ term: value, page: 1 });
      }
    }}
    itemToStringLabel={describe}
    onValueChange={(item) => {
      if (!item) return;
      focusTarget.current = "selection";
      onSelected(item);
      setText("");
      setOpen(false);
      setPaging({ term: "", page: 1 });
    }}
  >
    <div className="filter-field">
      {!inputProps && <label htmlFor={id}>{label}</label>}
      <Combobox.Input {...inputProps} aria-label={label} id={id} ref={inputRef} placeholder={placeholder} onFocus={() => setOpen(true)} />
      <Combobox.Portal>
      <Combobox.Positioner align="start" sideOffset={6} className={pickerStyles.positioner}>
        <Combobox.Popup className={pickerStyles.popup}>
          {text.trim().length < minQueryLength ? <p role="status">Type to search.</p>
            : !searchable || results.isPending ? <p role="status">Loading results...</p>
            : results.isError ? <div role="alert"><p>Could not load results: {results.error.message}</p><button type="button" onClick={() => results.refetch()}>Retry</button></div>
            : !items.length ? <p role="status">No matches.</p> : null}
          <Combobox.List aria-label={`${label} results`} aria-busy={searchable && results.isFetching}>
            {items.map((item) => <Combobox.Item key={item.id} value={item} className={pickerStyles.option}>{describeResult(item)}</Combobox.Item>)}
          </Combobox.List>
          {searchable && results.data && results.data.totalPages > 1 && <button type="button"
            disabled={page >= results.data.totalPages}
            onClick={() => { inputRef.current?.focus(); setPaging({ term: debounced, page: page + 1 }); }}>
            {page >= results.data.totalPages ? `End of ${results.data.totalPages} pages` : `More (page ${page} of ${results.data.totalPages})`}
          </button>}
        </Combobox.Popup>
      </Combobox.Positioner>
      </Combobox.Portal>
    </div>
  </Combobox.Root>;
}

// Takes the list envelope whole rather than four loose numbers: the page size is
// what turns "page 2 of 5" into the reader's actual position in the result set,
// and every caller already has the envelope in hand. Derived from the API's own
// list contract so the shape isn't restated here.
export type PaginationEnvelope = Omit<ListEnvelope<unknown>, "items">;

// The one page size, because the plans set one for the whole product: "Page size is 20
// everywhere a list paginates, unless an item says otherwise" (docs/archive/course/plans/00-index.md).
// Client-paged rails read it from here so they cannot drift from the routes, which take
// theirs from listQuery's DEFAULT_PAGE_SIZE.
export const PAGE_SIZE = 20;

// A page over a list the page already holds in full — a graph's names, a
// neighbourhood's neighbours, a search's lanes — rather than one the server pages:
// the rows to draw and the envelope Pagination states. Clamped, so the page can
// never sit past the end of a list that narrowed under it.
export function clientPage<T>(items: readonly T[], page: number) {
  const totalPages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const current = Math.min(page, totalPages);
  return {
    items: items.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE),
    envelope: { page: current, pageSize: PAGE_SIZE, total: items.length, totalPages },
  };
}

// The stateful sibling of the URL-driven lists (`useListQueryParams` pages through
// the address bar): it starts over when the `resetKey` does (a typed query, a
// changed facet), so a narrowed list is always read from its first page.
export function useClientPage<T>(items: readonly T[], resetKey: string) {
  const [page, setPage] = useState(1);
  useEffect(() => {
    setPage(1);
  }, [resetKey]);
  return { ...clientPage(items, page), setPage };
}

export function Pagination({
  envelope: { page, pageSize, total, totalPages },
  onGoToPage,
}: {
  envelope: PaginationEnvelope;
  onGoToPage: (page: number) => void;
}) {
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);

  return (
    <div className="pagination">
      <p>
        Entries {first}–{last} of {total} · Page {page} of {totalPages}
      </p>
      <button type="button" disabled={page <= 1} onClick={() => onGoToPage(page - 1)}>
        Previous
      </button>{" "}
      <button type="button" disabled={page >= totalPages} onClick={() => onGoToPage(page + 1)}>
        Next
      </button>
    </div>
  );
}
