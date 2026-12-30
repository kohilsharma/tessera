"use client";

import { lazy, Suspense, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  GENERATION_LENSES,
  LENS_LABELS,
  addToWatchlist,
  getBriefs,
  getMe,
  getStories,
  getStory,
  getStoryTimeline,
  getStoryAnalysis,
  makeFlashcards,
  mergeStories,
  removeFromThread,
  requestStoryAnalysis,
  requestStoryMarketRead,
  saveAnalysisToBrief,
  unmergeStory,
  updateBrief,
  type BriefSummary,
  type GenerationFailureCode,
  type GenerationLens,
  type StoryAnalysis,
  type StorySummary,
  type StoryDetail as StoryDetailData,
  type StoryThread,
} from "@/api/client";
import { AnalysisRegister } from "@/components/analysisRegister";
import { PERIOD_LABELS, TimelineRegister } from "@/components/timelineRegister";
import { InvestorMarketPanel } from "@/components/marketPanel";
import { ArticleEntry, DateStamp, Entry } from "@/components/indexArchetype";
import { SearchablePicker, SearchTermFilter } from "@/components/listControls";
import { Rail } from "@/components/rail";
import { RecordMasthead, RecordSection } from "@/components/recordArchetype";
import { queryState, unreadyState } from "@/components/queryState";
import { EmptyState, EntryList, ErrorState, PendingState } from "@/components/uiStates";
import { CoverageAttribution, CoverageSpectrum, RolePanel, SelectField } from "@/components/primitives";
import { Cards, GitMerge, Plus } from "@phosphor-icons/react";
import styles from "./StoryDetail.module.css";

function StudentStoryPanel({ story, analysis }: { story: StoryDetailData; analysis: StoryAnalysis | undefined }) {
  const cards = useMutation({ mutationFn: () => makeFlashcards(analysis!.id) });
  return (
    <RolePanel role="Student">
      <div className={styles.roleHeading}><div><h3>Study this Story</h3><p>{story.studentPanel?.collectionCount ?? 0} Brief{story.studentPanel?.collectionCount === 1 ? "" : "s"} saved</p></div><Cards aria-hidden size={24} weight="duotone" /></div>
      {analysis?.status === "completed" ? (
        <div className="record-actions">
          <button type="button" className="record-command" onClick={() => cards.mutate()} disabled={cards.isPending}><Cards aria-hidden size={18} /> {cards.isPending ? "Making cards…" : "Make flashcards"}</button>
        </div>
      ) : <p className="record-prose">Request an analysis below to make cited Flashcards or save this Story in a Brief.</p>}
      {cards.isError && <ErrorState>Could not make flashcards: {(cards.error as Error).message}</ErrorState>}
      {cards.isSuccess && <p role="status">Cards added to your deck.</p>}
    </RolePanel>
  );
}

function AdminStoryPanel({ story, storyId, onRefresh }: { story: NonNullable<StoryDetailData["adminPanel"]>; storyId: string; onRefresh: () => void }) {
  const [merged, setMerged] = useState<StorySummary | null>(null);
  // The shared picker, not a select over the 50 newest Stories (chapter 07 item 6): an older Story was not offered at all here. The
  // survivor is this record, so only the other half is chosen, and it is cleared on success because that Story is now gone.
  const merge = useMutation({
    mutationFn: () => mergeStories(storyId, merged!.id),
    onSuccess: () => {
      setMerged(null);
      onRefresh();
    },
  });
  const unmerge = useMutation({ mutationFn: (mergeId: string) => unmergeStory(mergeId), onSuccess: onRefresh });
  return (
    <RolePanel role="Admin">
      <div className={styles.roleHeading}><div><h3>Record controls</h3><p>Pipeline provenance and Story corrections.</p></div><GitMerge aria-hidden size={24} weight="duotone" /></div>
      <dl className={styles.adminLedger}>
        <div><dt>Clustering run</dt><dd>{story.clusteringRun ? `${story.clusteringRun.status} · ${new Date(story.clusteringRun.startedAt).toLocaleString()}` : "Not assembled by a recorded run"}</dd></div>
        <div><dt>Analysis prompt</dt><dd>{story.latestAnalysis ? `${story.latestAnalysis.promptVersion} · ${story.latestAnalysis.lens}` : "No analysis run yet"}</dd></div>
      </dl>
      <div className="record-actions">
        <SearchablePicker<StorySummary>
          lookupKey="merge-stories"
          label="Merge another Story"
          placeholder="Type a Story title…"
          selected={merged}
          onSelected={setMerged}
          fetchPage={(q, page) => getStories({ q, page, sort: "lastUpdatedAt:desc" })}
          describe={(candidate) => candidate.title}
        />
        <button type="button" className="record-command" onClick={() => merge.mutate()} disabled={!merged || merged.id === storyId || merge.isPending}><GitMerge aria-hidden size={18} /> {merge.isPending ? "Merging…" : "Merge"}</button>
      </div>
      {merge.isError && <ErrorState>Could not merge this Story: {(merge.error as Error).message}</ErrorState>}
      {story.mergeHistory.length > 0 && <><p className="record-prose">Showing {story.mergeHistory.length} of {story.mergeHistoryTotal} previous merges.</p><ul className={styles.mergeHistory}>{story.mergeHistory.map((item) => <li key={item.id}><span>{item.mergedStory.title}</span><button type="button" onClick={() => unmerge.mutate(item.id)} disabled={unmerge.isPending}>Unmerge</button></li>)}</ul></>}
      {unmerge.isError && <ErrorState>Could not unmerge this Story: {(unmerge.error as Error).message}</ErrorState>}
    </RolePanel>
  );
}

// Only an Admin opens it, so no reader downloads it: this is the heaviest page (epic #273, "Budgets").
const ConfirmDialog = lazy(() => import("@/components/confirmDialog").then((module) => ({ default: module.ConfirmDialog })));

// The Thread this Story is in (S05-02, ADR-0047): the Stories before it and those after it, never that one led to another. It shows the
// Thread's steps, and all of it when asked or when the steps leave nothing but this Story (several that began on one day are one step).
function ThreadSections({ storyId, thread, isAdmin }: { storyId: string; thread: StoryThread; isAdmin: boolean }) {
  const [showAll, setShowAll] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const queryClient = useQueryClient();
  const remove = useMutation({
    mutationFn: () => removeFromThread(storyId),
    // Every Story of the Thread lists the others, so none of their cached records is right any more.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["story"] }),
  });
  const here = thread.stories.findIndex((story) => story.id === storyId);
  const steps = new Set(thread.steps.map((story) => story.id));
  const everything = showAll || thread.steps.every((story) => story.id === storyId);
  const parts = [
    { heading: "Earlier in this affair", stories: thread.stories.slice(0, here) },
    { heading: "Later in this affair", stories: thread.stories.slice(here + 1) },
  ]
    .map((part) => ({ ...part, shown: everything ? part.stories : part.stories.filter((story) => steps.has(story.id)) }))
    .filter((part) => part.shown.length > 0);
  const leftOut = thread.total - 1 - parts.reduce((sum, part) => sum + part.shown.length, 0);
  return parts.map((part, index) => (
    <RecordSection key={part.heading} heading={part.heading}>
      <EntryList total={part.stories.length}>
        {part.shown.map((story) => (
          <Entry
            key={story.id}
            to={`/stories/${story.id}`}
            title={story.shortHeadline ?? story.title}
            meta={[
              { term: "First seen", value: <DateStamp iso={story.firstSeenAt} /> },
              { term: "Coverage", value: `${story.publisherCount} publisher${story.publisherCount === 1 ? "" : "s"}` },
            ]}
          />
        ))}
      </EntryList>
      {index === parts.length - 1 && (leftOut > 0 || isAdmin) && (
        <div className="record-actions">
          {leftOut > 0 && <button type="button" onClick={() => setShowAll(true)}>Show all {thread.total} Stories</button>}
          {isAdmin && <button type="button" onClick={() => setConfirming(true)}>Remove from this Thread</button>}
          {confirming && (
            <Suspense fallback={null}>
              <ConfirmDialog
                open
                title="Remove this Story from its Thread?"
                confirmLabel="Remove for good"
                pending={remove.isPending}
                error={remove.isError ? remove.error.message : null}
                onConfirm={() => remove.mutate()}
                onCancel={() => setConfirming(false)}
              >
                It stays out: no later clustering run puts it back. Its reporting and its analysis stay as they are.
              </ConfirmDialog>
            </Suspense>
          )}
        </div>
      )}
    </RecordSection>
  ));
}

// Why a failed run has nothing to show, in words a reader can act on. The detail behind a code (a provider's own error text)
// stays on the run and is never returned: "the provider is down" and "there is nothing to say" are different facts about the
// same empty screen. Ported from frontend/src/pages/StoryDetail.tsx.
const UNAVAILABLE: Record<GenerationFailureCode, string> = {
  provider_error: "The analysis provider did not answer.",
  unparseable_output: "The provider's answer could not be read.",
  schema_violation: "The provider answered outside the claim contract.",
  // Partial acceptance means a single bad claim is dropped rather than fatal (#54), so both of these are the harder case:
  // after dropping what could not be shown, too little was left to publish.
  invalid_citations: "Too little of it could be traced back to this Story's evidence, so none of it was displayed.",
  below_claim_floor: "Too little of it could be published as an analysis.",
  content_changed: "The underlying reporting changed while this analysis was being written.",
};

// One page, newest first: a picker is not an index, and /briefs is where every Brief
// is reachable. The count below the field says so when there are more.
const BRIEF_PICKER_PAGE_SIZE = 50;

// Ported from frontend/src/pages/StoryDetail.tsx (S01-17).
function AnalysisSaveControl({
  generationRunId,
  label,
  emptyLabel,
}: {
  generationRunId: string;
  label: string;
  emptyLabel: string;
}) {
  const router = useRouter();
  const [targetBriefId, setTargetBriefId] = useState("");
  const briefs = useQuery({
    queryKey: ["briefs", "analysis-save-picker"],
    queryFn: () => getBriefs({ page: 1, pageSize: BRIEF_PICKER_PAGE_SIZE, sort: "updatedAt:desc" }),
  });
  const save = useMutation({
    mutationFn: () =>
      targetBriefId
        ? updateBrief(targetBriefId, { generationRunId })
        : saveAnalysisToBrief(generationRunId),
    onSuccess: (brief) => router.push(`/briefs/${brief.id}`),
  });
  const options: BriefSummary[] = briefs.data?.items ?? [];
  const total = briefs.data?.total ?? 0;

  return (
    <>
      {unreadyState(briefs, { pending: "Loading your Briefs…", failure: "Could not load your Briefs" })}
      <SelectField
        label={label}
        value={targetBriefId}
        onChange={(event) => setTargetBriefId(event.target.value)}
        disabled={briefs.isPending || briefs.isError || save.isPending}
      >
        <option value="">{emptyLabel}</option>
        {options.map((brief) => (
          <option key={brief.id} value={brief.id}>
            {brief.title} ({brief.articleCount}/{brief.articleCapacityLimit})
          </option>
        ))}
      </SelectField>
      {total > options.length && (
        <p className="record-prose">Showing your {options.length} most recently updated Briefs of {total}.</p>
      )}
      <button type="button" className="record-command" onClick={() => save.mutate()} disabled={save.isPending}>
        <Plus aria-hidden size={18} /> {save.isPending ? "Saving…" : "Save analysis"}
      </button>
      {save.isError && <ErrorState>Could not save this analysis: {(save.error as Error).message}</ErrorState>}
    </>
  );
}

// Ported from frontend/src/pages/StoryDetail.tsx (S01-09). The record, its rail and its coverage register are
// here, with the Analysis section: it reads an existing analysis (S01-10, #129), requests one (S01-15, #134) and
// saves it into a Brief (S01-17). The Student desk is S01-18, the Investor market section is S01-16 and the Operator panel
// (merge and unmerge) is S01-21.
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
  const queryClient = useQueryClient();
  const analysisKey = ["story-analysis", id, isAdmin ? adminLens : me.data?.role];
  const existingAnalysis = useQuery({
    queryKey: analysisKey,
    queryFn: () => getStoryAnalysis(id, isAdmin ? adminLens : undefined),
    enabled: ["student", "investor", "admin"].includes(me.data?.role ?? ""),
  });
  // A mutation, not a query: asking for an analysis may spend money and create a run, so it happens when a reader asks and
  // never on render. Repeating it is cheap (the backend answers a second identical request with the run it already has), but
  // that is the backend's decision to make, not a reason to poll it.
  const analysis = useMutation({
    mutationFn: () => requestStoryAnalysis(id, isAdmin ? adminLens : undefined),
    onSuccess: (data) => queryClient.setQueryData(analysisKey, data),
  });
  const produced =
    analysis.data && (!isAdmin || analysis.data.lens === adminLens) ? analysis.data : (existingAnalysis.data ?? undefined);
  const marketRead = useMutation({ mutationFn: () => requestStoryMarketRead(id) });
  const watchlist = useMutation({ mutationFn: (ticker: string) => addToWatchlist({ kind: "ticker", value: ticker }) });
  // Chapter 04 item 8: the in-story search. Client-side, because a Story's accepted membership is small by
  // construction — a round trip to narrow a list already on the page would spend a request to hold the same
  // rows back.
  const [coverageQuery, setCoverageQuery] = useState("");

  const record = queryState(query, {
    pending: "Loading Story…",
    failure: "Could not load Story",
    notFound: <><p>Story not found.</p><Link href="/stories">Browse Stories</Link></>,
  });
  if (!record.ready) return record.state;

  const story = record.data;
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
        {me.data?.role === "student" && <RecordSection heading="Your desk"><StudentStoryPanel story={story} analysis={produced} /></RecordSection>}
        {me.data?.role === "admin" && story.adminPanel && <RecordSection heading="Operator panel"><AdminStoryPanel story={story.adminPanel} storyId={story.id} onRefresh={() => query.refetch()} /></RecordSection>}

        {story.thread && <ThreadSections key={story.id} storyId={story.id} thread={story.thread} isAdmin={isAdmin} />}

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
          {existingAnalysis.isPending && !analysis.isPending && <PendingState>Checking for an existing analysis…</PendingState>}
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
              <div className="record-actions">
                {/* The one control an Admin needs and a reader must not have: a Lens is the reader's role, so
                    offering it to a Student would be offering to read as somebody else. */}
                {isAdmin && (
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
                )}
                <button type="button" className="record-command" onClick={() => analysis.mutate()} disabled={analysis.isPending}>
                  {analysis.isPending ? "Analysing…" : produced || analysis.isError ? "Try again" : "Request analysis"}
                </button>
              </div>
            </>
          )}
          {analysis.isPending && <PendingState>Selecting evidence and writing claims…</PendingState>}
          {analysis.isError && <ErrorState>Could not analyse this Story: {(analysis.error as Error).message}</ErrorState>}
          {produced?.status === "failed" && (
            <ErrorState>
              <p>This analysis is unavailable. {UNAVAILABLE[produced.failureCode ?? "provider_error"]}</p>
            </ErrorState>
          )}
          {completed &&
            (produced.claims.length === 0 ? (
              <EmptyState>This analysis produced no claims that could be cited.</EmptyState>
            ) : (
              <>
                <AnalysisRegister analysis={produced} />
                {produced.reused && <p role="status">This analysis was reused; it was not regenerated.</p>}
                {/* Offered to the two roles that own Briefs, and to nobody else: an Admin owns no artefacts (ADR-0004), so the API
                    refuses them this exactly as it refuses them a Brief. Waits for the identity to resolve rather than assuming a
                    reader, so an Admin never sees a command that would 403. */}
                {me.data && ["student", "investor"].includes(me.data.role) && (
                  <div className="record-actions">
                    <AnalysisSaveControl generationRunId={produced.id} label="Save analysis to" emptyLabel="A new Brief" />
                  </div>
                )}
              </>
            ))}
        </RecordSection>

        {/* The market panel below the Analysis (item 8): it is a lens on the reporting, so the reporting's analysis is
            read first. Chapter 06 owns the panel's contents. */}
        {me.data?.role === "investor" && (
          <RecordSection heading="Market intelligence">
            <InvestorMarketPanel
              markets={story.market}
              status={story.marketStatus}
              total={story.marketTotal}
              onRetry={() => query.refetch()}
              retrying={query.isFetching}
              read={marketRead.data?.marketRead}
              onGenerateRead={() => marketRead.mutate()}
              generatingRead={marketRead.isPending}
              readError={marketRead.error as Error | null}
              onAddWatchlist={(ticker) => watchlist.mutate(ticker)}
              addingWatchlist={watchlist.isPending}
            />
            {watchlist.isError && <ErrorState>Could not add this Ticker to your watchlist: {(watchlist.error as Error).message}</ErrorState>}
            {watchlist.isSuccess && <p role="status">Ticker added to your watchlist.</p>}
          </RecordSection>
        )}

        {/* #64: the reporting ordered over time against the analytical events that happened to it. */}
        <RecordSection id="timeline" heading="Timeline">
          {unreadyState(timeline, { pending: "Assembling this Story's timeline…", failure: "Could not load this Story's timeline" })}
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
