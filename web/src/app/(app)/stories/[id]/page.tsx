"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ApiError, getStory } from "@/api/client";
import { ArticleEntry } from "@/components/indexArchetype";
import { SearchTermFilter } from "@/components/listControls";
import { Rail } from "@/components/rail";
import { RecordMasthead, RecordSection } from "@/components/recordArchetype";
import { EmptyState, EntryList, PendingState, RefusedState, RetryableError } from "@/components/uiStates";
import { CoverageAttribution, CoverageSpectrum } from "@/components/primitives";

// Ported from frontend/src/pages/StoryDetail.tsx (S01-09). The record, its rail and its coverage register are
// here. Three things the reference page also carries stay out until the ticket that ports their API:
//   - the Analysis section and its Save control (S01-10, #129; Request analysis is S01-15, #134)
//   - the Timeline section and the rail's "Timeline summary" (S01-11, #130)
//   - the role panels: the Student desk (S01-17/S01-18), the Operator panel (S01-21) and the Investor
//     market section (S01-16). `GET /stories/:id` already answers their fields.
// Each goes where its comment sits, so the page order stays the reference's.
export default function StoryDetailPage() {
  const { id } = useParams<{ id: string }>();
  const query = useQuery({ queryKey: ["story", id], queryFn: () => getStory(id) });
  // Chapter 04 item 8: the in-story search. Client-side, because a Story's accepted membership is small by
  // construction — a round trip to narrow a list already on the page would spend a request to hold the same
  // rows back.
  const [coverageQuery, setCoverageQuery] = useState("");

  if (query.isPending) return <PendingState>Loading Story…</PendingState>;
  if (query.isError && query.error instanceof ApiError && query.error.status === 403)
    return <RefusedState>{query.error.message}</RefusedState>;
  if (query.isError)
    return (
      <RetryableError
        message={`Could not load Story: ${(query.error as Error).message}`}
        onRetry={() => query.refetch()}
        retrying={query.isFetching}
      />
    );

  if (!query.data) return <EmptyState><p>Story not found.</p><Link href="/stories">Browse Stories</Link></EmptyState>;

  const story = query.data;
  const coverage = coverageQuery.trim()
    ? story.articles.filter((article) => {
        const needle = coverageQuery.trim().toLowerCase();
        return (
          article.title.toLowerCase().includes(needle) ||
          article.publisher.name.toLowerCase().includes(needle)
        );
      })
    : story.articles;
  // Distinct publishers among the accepted members, once rather than per render
  // of the ledger row that states it.
  const publisherCount = new Set(story.articles.map((article) => article.publisher.id)).size;

  return (
    <main>
      <RecordMasthead
        folio="Story"
        back={{ to: "/stories", label: "Back to Stories" }}
        title={story.title}
        dek={story.summary}
      />

      {/* The rail (chapter 02's content list, filled by chapter 04 item 8): the
          spectrum a reader scans the coverage by, the ledger facts, and a way into
          the timeline — beside the reading rather than above it. */}
      <Rail
        aside={
          <>
            <RecordSection heading="Coverage spectrum">
              <CoverageSpectrum spectrum={story.coverageSpectrum} />
              {/* The credit the rating travels with, stated once for the one
                  spectrum this record draws. */}
              <CoverageAttribution />
            </RecordSection>
            <RecordSection heading="Ledger">
              <dl className="record-note">
                <div>
                  <dt>Category</dt>
                  <dd>{story.category}</dd>
                </div>
                <div>
                  <dt>Coverage</dt>
                  {/* A link, because the section it names is one page-scroll
                      away and a bare count reads as a way in that is not — the
                      defect item 8 names. */}
                  <dd>
                    <a href="#coverage">
                      {story.articleCount} article{story.articleCount === 1 ? "" : "s"}
                    </a>
                  </dd>
                </div>
                <div>
                  <dt>Publishers</dt>
                  {/* Derived from the accepted members this page already holds:
                  a distinct-publisher count is what the analysis eligibility
                  rule reads, and the API sends no separate number. */}
                  <dd>
                    {publisherCount} publisher{publisherCount === 1 ? "" : "s"}
                  </dd>
                </div>
                <div>
                  <dt>First seen</dt>
                  <dd>
                    <time dateTime={story.firstSeenAt}>{new Date(story.firstSeenAt).toLocaleDateString()}</time>
                  </dd>
                </div>
                <div>
                  <dt>Last seen</dt>
                  <dd>
                    <time dateTime={story.lastSeenAt}>{new Date(story.lastSeenAt).toLocaleDateString()}</time>
                  </dd>
                </div>
                <div>
                  {/* A third clock, and the one "what is new" reads: when the Story's
                      membership last changed, which the publish dates above do not say. */}
                  <dt>Updated</dt>
                  <dd>
                    <time dateTime={story.lastUpdatedAt}>{new Date(story.lastUpdatedAt).toLocaleDateString()}</time>
                  </dd>
                </div>
              </dl>
            </RecordSection>
            {/* Slot (S01-11): the "Timeline summary" section, linking to #timeline. */}
          </>
        }
      >
        {/* Slot (S01-17, S01-18, S01-21): the Student "Your desk" and Admin "Operator panel" sections. */}

        {/* The record's coverage register, in its own section above the timeline
            (item 8): the reporting is what everything else on this page cites, so
            it is listed as itself — not under a heading about time. */}
        <RecordSection id="coverage" heading="Coverage">
          <SearchTermFilter
            value={coverageQuery}
            onChange={setCoverageQuery}
            placeholder="Search titles and publishers…"
          />
          {story.articles.length === 0 ? (
            /* A fact about the Story, not a failed request: "no accepted reporting"
                and "nothing matched what you typed" are different empty screens. */
            <EmptyState>This Story has no accepted reporting yet.</EmptyState>
          ) : coverage.length === 0 ? (
            <EmptyState>No coverage matches "{coverageQuery.trim()}".</EmptyState>
          ) : (
            <EntryList total={coverage.length}>
              {coverage.map((article) => (
                <ArticleEntry key={article.id} article={article} />
              ))}
            </EntryList>
          )}
        </RecordSection>

        {/* Slot (S01-10): the "Analysis" section, above the market panel. */}

        {/* Slot (S01-16): the Investor "Market intelligence" section. */}

        {/* Slot (S01-11): the "Timeline" section (id="timeline"). */}
      </Rail>
    </main>
  );
}
