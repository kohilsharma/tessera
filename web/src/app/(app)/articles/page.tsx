"use client";

import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import { ANALYSIS_TEXT_MODES, getArticles, type LeaningBand } from "@/api/client";
import { Entry, FilterRegister, IndexPage } from "@/components/indexArchetype";
import {
  DateRangeFilter,
  FilterSelect,
  LeaningFilter,
  Pagination,
  PublisherTypeahead,
  SortDirectionFilter,
  useListQueryParams,
} from "@/components/listControls";
import { EmptyState, EntryList, PendingState, RetryableError } from "@/components/uiStates";
import { Leaning, LeaningAttribution } from "@/components/primitives";

// The article index (chapter 04 item 6), added inside ADR-0022's invariant:
// every row is an accepted Story member, so the list is the reporting a reader
// can actually open — never the 40,000 bodyless firehose rows behind it. The
// backend enforces that through the shared membership predicate; this page just
// lists what it serves.
function ArticlesIndex() {
  const list = useListQueryParams();
  const leaning = ["left", "centre", "right"].includes(list.get("leaning"))
    ? (list.get("leaning") as LeaningBand)
    : undefined;
  const publisherId = list.get("publisher") || undefined;
  const textMode = list.get("textMode") || undefined;

  const query = useQuery({
    queryKey: ["articles", { ...list, leaning, publisher: publisherId, textMode }],
    queryFn: () =>
      getArticles({
        sort: `publishedAt:${list.sortDir}`,
        dateFrom: list.dateFrom || undefined,
        dateTo: list.dateTo || undefined,
        page: list.page,
        leaning,
        publisher: publisherId,
        textMode: textMode as keyof typeof ANALYSIS_TEXT_MODES | undefined,
      }),
  });

  const page = query.isSuccess && query.data.items.length > 0 ? query.data : null;

  return (
    <IndexPage
      title="Articles"
      rail={
        <>
          <FilterRegister label="Filter Articles">
            {/* The name rides beside the id so a shared link — and the pill itself —
                states which publisher the filter is, not just that one is set. */}
            <PublisherTypeahead
              selected={publisherId ? { id: publisherId, name: list.get("publisherName") || "Publisher" } : null}
              onChange={(next) => list.updateFilters({ publisher: next?.id ?? "", publisherName: next?.name ?? "" })}
            />{" "}
            <LeaningFilter value={leaning ?? ""} onChange={(value) => list.updateFilter("leaning", value)} />{" "}
            <FilterSelect
              label="Text"
              value={textMode ?? ""}
              options={(Object.keys(ANALYSIS_TEXT_MODES) as (keyof typeof ANALYSIS_TEXT_MODES)[]).map((mode) => ({
                value: mode,
                label: ANALYSIS_TEXT_MODES[mode].label,
              }))}
              onChange={(value) => list.updateFilter("textMode", value)}
            />{" "}
            <DateRangeFilter
              label="Published"
              from={list.dateFrom}
              to={list.dateTo}
              onChange={list.updateFilter}
            />{" "}
            <SortDirectionFilter
              value={list.sortDir}
              onChange={(value) => list.updateFilter("sort", `publishedAt:${value}`)}
            />
          </FilterRegister>
          {page && <Pagination envelope={page} onGoToPage={list.goToPage} />}
        </>
      }
    >
      {query.isPending && <PendingState>Loading Articles…</PendingState>}
      {query.isError && (
        <RetryableError
          message={`Could not load Articles: ${(query.error as Error).message}`}
          onRetry={() => query.refetch()}
          retrying={query.isFetching}
        />
      )}
      {query.isSuccess && query.data.items.length === 0 && (
        <EmptyState>
          {list.hasFilters ? (
            <>
              <p>No Articles match these filters.</p>
              <button type="button" onClick={list.clearFilters}>
                Clear filters
              </button>
            </>
          ) : (
            <p>No Articles have been clustered into Stories yet.</p>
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
                { term: "Story", value: article.story.title },
                {
                  term: "Published",
                  value: <time dateTime={article.publishedAt}>{new Date(article.publishedAt).toLocaleDateString()}</time>,
                },
                { term: "Text", value: ANALYSIS_TEXT_MODES[article.analysisTextMode]?.label ?? article.analysisTextMode },
                { term: "Leaning", value: <Leaning leaning={article.publisherLeaning} /> },
              ]}
            />
          ))}
        </EntryList>
      )}
      {page && (
        <LeaningAttribution
          sources={page.items.flatMap((article) => (article.publisherLeaning ? [article.publisherLeaning.source] : []))}
        />
      )}
    </IndexPage>
  );
}

// useSearchParams needs a boundary above it for the static build; the fallback is the page's own pending state.
export default function ArticlesPage() {
  return (
    <Suspense fallback={<main><PendingState>Loading Articles…</PendingState></main>}>
      <ArticlesIndex />
    </Suspense>
  );
}
