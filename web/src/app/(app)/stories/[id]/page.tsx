"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  ApiError,
  GENERATION_LENSES,
  LENS_LABELS,
  getMe,
  getStory,
  getStoryTimeline,
  getStoryAnalysis,
  type GenerationLens,
} from "@/api/client";
import { AnalysisRegister } from "@/components/analysisRegister";
import { PERIOD_LABELS, TimelineRegister } from "@/components/timelineRegister";
import { ArticleEntry } from "@/components/indexArchetype";
import { SearchTermFilter } from "@/components/listControls";
import { Rail } from "@/components/rail";
import { RecordMasthead, RecordSection } from "@/components/recordArchetype";
import { EmptyState, EntryList, ErrorState, PendingState, RefusedState, RetryableError } from "@/components/uiStates";
import { CoverageAttribution, CoverageSpectrum } from "@/components/primitives";

// Ported from frontend/src/pages/StoryDetail.tsx (S01-09). The record, its rail and its coverage register are
// here. Two things the reference page also carries stay out until the ticket that ports their API:
//   - the Analysis section's Request analysis command and its failed-run state (S01-15, #134), and its Save
//     control (the Brief tickets). The section reads an existing analysis (S01-10, #129).
//   - the role panels: the Student desk (S01-17/S01-18), the Operator panel (S01-21) and the Investor
//     market section (S01-16). `GET /stories/:id` already answers their fields.
// Each goes where its comment sits, so the page order stays the reference's.
export default function StoryDetailPage() {
  const { id } = useParams<{ id: string }>();
  const query = useQuery({ queryKey: ["story", id], queryFn: () => getStory(id) });
  // Read from the cache the shell's identity menu fills. An Admin is the one caller who must say which Lens they
  // read through, because they are neither audience (ADR-0027).
  const me = useQuery({ queryKey: ["me"], queryFn: getMe });
  // A fetch on render: a timeline is computed from rows that already exist (ADR-0020), and its own request,
  // so this register owns its own four states.
  const timeline = useQuery({ queryKey: ["story-timeline", id], queryFn: () => getStoryTimeline(id), enabled: !!id });
  const isAdmin = me.data?.role === "admin";
  const [adminLens, setAdminLens] = useState<GenerationLens>("student_context");
  const existingAnalysis = useQuery({
    queryKey: ["story-analysis", id, isAdmin ? adminLens : me.data?.role],
    queryFn: () => getStoryAnalysis(id, isAdmin ? adminLens : undefined),
    enabled: ["student", "investor", "admin"].includes(me.data?.role ?? ""),
  });
  const produced = existingAnalysis.data ?? undefined;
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
  const completed = produced?.status === "completed";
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
            {/* The timeline in one line, linking to the section that carries it —
                stated only where there is a timeline to state; a Story with none
                says so in its own section, not from the rail. */}
            {timeline.data && (timeline.data.points.length > 0 || timeline.data.events.length > 0) && (
              <RecordSection heading="Timeline summary">
                <p className="record-prose">
                  <a href="#timeline">
                    {timeline.data.from && timeline.data.to ? (
                      <>
                        Reporting {PERIOD_LABELS[timeline.data.granularity]},{" "}
                        {new Date(timeline.data.from).toLocaleDateString()} to{" "}
                        {new Date(timeline.data.to).toLocaleDateString()}.
                      </>
                    ) : (
                      <>No datable reporting yet.</>
                    )}
                  </a>
                </p>
              </RecordSection>
            )}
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

        {/* The flagship, on the record it analyses. Above the market panel, because the market panel is a lens on
            the reporting and the reporting's analysis comes first (item 8). */}
        <RecordSection heading="Analysis">
          {existingAnalysis.isPending && <PendingState>Checking for an existing analysis…</PendingState>}
          {existingAnalysis.isError && (
            <ErrorState>Could not load this Story's existing analysis: {(existingAnalysis.error as Error).message}</ErrorState>
          )}
          {!completed && (
            <>
              <p className="record-prose">
                An analysis compares how these outlets reported this story. Every claim it makes cites the
                reporting behind it, and any claim that cannot be traced back to this Story's evidence is
                never shown.
              </p>
              {/* The one control an Admin needs and a reader must not have: a Lens is the reader's role, so
                  offering it to a Student would be offering to read as somebody else. Slot (S01-15): the
                  "Request analysis" button joins it. */}
              {isAdmin && (
                <div className="record-actions">
                  <label className="filter-field">
                    Lens
                    <select value={adminLens} onChange={(event) => setAdminLens(event.target.value as GenerationLens)}>
                      {GENERATION_LENSES.map((lens) => (
                        <option key={lens} value={lens}>
                          {LENS_LABELS[lens]}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              )}
            </>
          )}
          {completed &&
            (produced.claims.length === 0 ? (
              <EmptyState>This analysis produced no claims that could be cited.</EmptyState>
            ) : (
              <AnalysisRegister analysis={produced} />
            ))}
        </RecordSection>

        {/* Slot (S01-16): the Investor "Market intelligence" section. */}

        {/* #64: the reporting ordered over time against the analytical events that happened to it. */}
        <RecordSection id="timeline" heading="Timeline">
          {timeline.isPending && <PendingState>Assembling this Story's timeline…</PendingState>}
          {timeline.isError && (
            <RetryableError
              message={`Could not load this Story's timeline: ${(timeline.error as Error).message}`}
              onRetry={() => timeline.refetch()}
              retrying={timeline.isFetching}
            />
          )}
          {timeline.data &&
            (timeline.data.points.length === 0 && timeline.data.events.length === 0 ? (
              <EmptyState>This Story has no datable reporting yet.</EmptyState>
            ) : (
              <TimelineRegister timeline={timeline.data} />
            ))}
        </RecordSection>
      </Rail>
    </main>
  );
}
