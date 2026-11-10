"use client";

// Ported from frontend/src/pages/Search.tsx (S01-11).
import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { search, type SearchSortField } from "@/api/client";
import { Entry, FilterRegister, IndexPage } from "@/components/indexArchetype";
import {
  CategoryFilter,
  DateRangeFilter,
  Pagination,
  SearchTermFilter,
  SortDirectionFilter,
  SortFieldFilter,
  TickerFilter,
  useListQueryParams,
} from "@/components/listControls";
import { EmptyState, EntryList, PendingState, RetryableError } from "@/components/uiStates";

// The third page on the Index archetype (#32). A result is an Article in the
// corpus, so it is registered like one: its Publisher and its Story in the
// ledger, not trailed after the title as prose.
function SearchIndex() {
  // "q" survives Clear filters: clearing the category on a search must not also
  // throw away the term the results are for. Neither does "ticker": a Ticker
  // stands in for a term entirely (chapter 06 item 4), so clearing filters on
  // one keeps the thing the results are of.
  const list = useListQueryParams(["q", "sort", "ticker"]);
  const q = list.get("q");
  const ticker = list.get("ticker");
  const sortField: SearchSortField = list.sortField === "publishedAt" ? "publishedAt" : "relevance";

  const query = useQuery({
    queryKey: ["search", { ...list, q, ticker, sortField }],
    queryFn: () =>
      search({
        q,
        ticker: ticker || undefined,
        category: list.category || undefined,
        sort: `${sortField}:${list.sortDir}`,
        dateFrom: list.dateFrom || undefined,
        dateTo: list.dateTo || undefined,
        page: list.page,
      }),
    // A Ticker alone is a question — "the reporting behind AAPL" — so it
    // enables the search without a term, and relevance reads as newest first.
    enabled: q.trim().length > 0 || ticker.trim().length > 0,
  });

  const page = query.isSuccess && query.data.items.length > 0 ? query.data : null;

  return (
    <IndexPage
      title="Search"
      // The other reading of the same query (#65), carrying the query with it: a reader
      // who has searched switches how they read it rather than typing it again.
      action={
        <Link className="index-switch" href={`/timeline${list.queryString ? `?${list.queryString}` : ""}`}>
          Read as a timeline
        </Link>
      }
      rail={
        <>
          {/* The term sits in the register with the filters, as the one control that is not a
              filter (listControls.tsx). */}
          <FilterRegister label="Search and filter Articles">
            <SearchTermFilter value={q} onChange={(value) => list.updateFilter("q", value)} />{" "}
            <TickerFilter value={ticker} onChange={(value) => list.updateFilter("ticker", value)} />{" "}
            <CategoryFilter value={list.category} onChange={(value) => list.updateFilter("category", value)} />{" "}
            <SortFieldFilter
              value={sortField}
              options={[
                { value: "relevance", label: "Relevance" },
                { value: "publishedAt", label: "Date published" },
              ]}
              onChange={(value) => list.updateFilter("sort", `${value}:${list.sortDir}`)}
            />{" "}
            <SortDirectionFilter
              value={list.sortDir}
              onChange={(value) => list.updateFilter("sort", `${sortField}:${value}`)}
            />{" "}
            <DateRangeFilter
              label="Published from"
              from={list.dateFrom}
              to={list.dateTo}
              onChange={list.updateFilter}
            />
          </FilterRegister>
          {page && <Pagination envelope={page} onGoToPage={list.goToPage} />}
        </>
      }
    >
      {/* Three empty states, all distinct: nothing asked for yet, a term that
          matched nothing, and a term whose filters matched nothing. */}
      {!q.trim() && !ticker.trim() && (
        <EmptyState>Enter a search term or a Ticker to find Articles across the corpus.</EmptyState>
      )}
      {(query.isPending && (q.trim() || ticker.trim())) && <PendingState>Searching…</PendingState>}
      {query.isError && (
        <RetryableError
          message={`Could not run this search: ${(query.error as Error).message}`}
          onRetry={() => query.refetch()}
          retrying={query.isFetching}
        />
      )}
      {query.isSuccess && query.data.items.length === 0 && (
        <EmptyState>
          <p>No Articles match {q.trim() ? <>“{q}”</> : <>the Ticker {ticker}</>}.</p>
          {list.hasFilters && (
            <button type="button" onClick={list.clearFilters}>
              Clear filters
            </button>
          )}
        </EmptyState>
      )}
      {page && (
        <EntryList total={page.total}>
          {page.items.map((article) => (
            <Entry
              key={article.id}
              to={`/articles/${article.id}`}
              title={article.title}
              meta={[
                { term: "Publisher", value: article.publisher.name },
                {
                  term: "Story",
                  value: <Link href={`/stories/${article.story.id}`}>{article.story.title}</Link>,
                },
                {
                  term: "Published",
                  value: (
                    <time dateTime={article.publishedAt}>
                      {new Date(article.publishedAt).toLocaleDateString()}
                    </time>
                  ),
                },
              ]}
            />
          ))}
        </EntryList>
      )}
    </IndexPage>
  );
}

// useSearchParams needs a boundary above it for the static build; the fallback is the page's own pending state.
export default function SearchPage() {
  return (
    <Suspense fallback={<main><PendingState>Searching…</PendingState></main>}>
      <SearchIndex />
    </Suspense>
  );
}
