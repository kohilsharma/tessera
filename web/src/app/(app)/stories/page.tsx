"use client";

import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import { getStories, type LeaningBand, type StorySortField } from "@/api/client";
import { Entry, FilterRegister, IndexPage } from "@/components/indexArchetype";
import {
  CategoryFilter,
  DateRangeFilter,
  HasAnalysisFilter,
  LeaningFilter,
  Pagination,
  PublisherTypeahead,
  SortDirectionFilter,
  SortFieldFilter,
  useListQueryParams,
} from "@/components/listControls";
import { EmptyState, EntryList, PendingState, RetryableError } from "@/components/uiStates";
import { CoverageAttribution, CoverageSpectrum } from "@/components/primitives";

// The first page on the Index archetype (#31): filter register, ruled entries,
// pagination. Everything shaped here is shared — see components/indexArchetype.
function StoriesIndex() {
  const list = useListQueryParams();
  // lastUpdatedAt is the default: "new" on this list is a membership change, not
  // the newest member's publish date.
  const sortField: StorySortField =
    list.sortField === "title" || list.sortField === "firstSeenAt" ? list.sortField : "lastUpdatedAt";
  const leaning = ["left", "centre", "right"].includes(list.get("leaning"))
    ? (list.get("leaning") as LeaningBand)
    : undefined;
  const publisherId = list.get("publisher") || undefined;
  const hasAnalysis = list.get("hasAnalysis") === "true" ? true : undefined;
  // Chapter 07 item 4: the run a drill-down landed on. Sent straight through and
  // never a control, for the same reason the article index's run filter is not.
  const clusteringRunId = list.get("clusteringRunId") || undefined;

  const query = useQuery({
    queryKey: ["stories", { ...list, sortField, leaning, publisher: publisherId, hasAnalysis, clusteringRunId }],
    queryFn: () =>
      getStories({
        category: list.category || undefined,
        sort: `${sortField}:${list.sortDir}`,
        dateFrom: list.dateFrom || undefined,
        dateTo: list.dateTo || undefined,
        page: list.page,
        leaning,
        publisher: publisherId,
        hasAnalysis,
        clusteringRunId,
      }),
  });

  // The rail's pagination needs the envelope whether or not the list is drawn,
  // and the two read the same success, so it is decided once here rather than
  // asserted twice below.
  const page = query.isSuccess && query.data.items.length > 0 ? query.data : null;

  return (
    <IndexPage
      title="Stories"
      rail={
        <>
          <FilterRegister label="Filter Stories">
            <CategoryFilter value={list.category} onChange={(value) => list.updateFilter("category", value)} />{" "}
            <LeaningFilter value={leaning ?? ""} onChange={(value) => list.updateFilter("leaning", value)} />{" "}
            {/* The name rides beside the id so a shared link — and the pill itself —
                states which publisher the filter is, not just that one is set. */}
            <PublisherTypeahead
              selected={
                publisherId ? { id: publisherId, name: list.get("publisherName") || "Publisher" } : null
              }
              onChange={(next) =>
                list.updateFilters({ publisher: next?.id ?? "", publisherName: next?.name ?? "" })
              }
            />{" "}
            <HasAnalysisFilter
              value={Boolean(hasAnalysis)}
              onChange={(value) => list.updateFilter("hasAnalysis", value ? "true" : "")}
            />{" "}
            <SortFieldFilter
              value={sortField}
              options={[
                { value: "lastUpdatedAt", label: "Last updated" },
                { value: "firstSeenAt", label: "Date first seen" },
                { value: "title", label: "Title" },
              ]}
              onChange={(value) => list.updateFilter("sort", `${value}:${list.sortDir}`)}
            />{" "}
            <SortDirectionFilter
              value={list.sortDir}
              onChange={(value) => list.updateFilter("sort", `${sortField}:${value}`)}
            />{" "}
            <DateRangeFilter
              label="First seen from"
              from={list.dateFrom}
              to={list.dateTo}
              onChange={list.updateFilter}
            />
          </FilterRegister>
          {/* Once per page, not once per row: every spectrum on this list draws
              from the same ratings, so the credit they all need is stated one
              time beside the filter that narrows on it. */}
          <CoverageAttribution />
          {page && <Pagination envelope={page} onGoToPage={list.goToPage} />}
        </>
      }
    >
      {query.isPending && <PendingState>Loading Stories…</PendingState>}
      {query.isError && (
        <RetryableError
          message={`Could not load Stories: ${(query.error as Error).message}`}
          onRetry={() => query.refetch()}
          retrying={query.isFetching}
        />
      )}
      {/* Two empty states, kept apart: filters that matched nothing are the
          reader's to undo, an unseeded corpus is not. Saying "no Stories match
          these filters" with no filters applied would misdescribe the cause. */}
      {query.isSuccess && query.data.items.length === 0 && (
        <EmptyState>
          {list.hasFilters ? (
            <>
              <p>No Stories match these filters.</p>
              <button type="button" onClick={list.clearFilters}>
                Clear filters
              </button>
            </>
          ) : (
            <p>
              The corpus is empty — run <code>uv run tessera seed</code> in <code>server/</code> to load the demo
              Stories.
            </p>
          )}
        </EmptyState>
      )}
      {page && (
        <EntryList total={page.total}>
          {page.items.map((story) => (
            <Entry
              key={story.id}
              to={`/stories/${story.id}`}
              title={story.title}
              meta={[
                { term: "Category", value: story.category },
                {
                  term: "Coverage",
                  value: `${story.articleCount} article${story.articleCount === 1 ? "" : "s"}`,
                },
                {
                  term: "First seen",
                  value: (
                    <time dateTime={story.firstSeenAt}>{new Date(story.firstSeenAt).toLocaleDateString()}</time>
                  ),
                },
                // Two clocks, two labels: when coverage began, and when the
                // Story's membership last changed.
                {
                  term: "Updated",
                  value: (
                    <time dateTime={story.lastUpdatedAt}>{new Date(story.lastUpdatedAt).toLocaleDateString()}</time>
                  ),
                },
                { term: "Spectrum", value: <CoverageSpectrum spectrum={story.coverageSpectrum} /> },
              ]}
            />
          ))}
        </EntryList>
      )}
    </IndexPage>
  );
}

// useSearchParams needs a boundary above it for the static build; the fallback is the page's own pending state.
export default function StoriesPage() {
  return (
    <Suspense fallback={<main><PendingState>Loading Stories…</PendingState></main>}>
      <StoriesIndex />
    </Suspense>
  );
}
