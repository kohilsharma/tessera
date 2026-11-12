"use client";

// Ported from frontend/src/pages/adminRegisters.tsx (S01-21): the clustering ledger, the review queue and the Story merge form,
// unchanged in markup and behaviour. Only the router link (next/link), the import paths and the worker hint (now the Celery
// clustering worker) differ. Each owns its own requests and commands, so a refusal is stated where it happened.
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import {
  decidePendingAssignment,
  getPendingAssignments,
  getStories,
  mergeStories,
  runClustering,
  type AssignmentDecision,
  type ClusteringRunSummary,
  type StorySummary,
} from "@/api/client";
import { DashboardRegister, RegisterRow } from "@/components/dashboardArchetype";
import { Pagination, SearchablePicker } from "@/components/listControls";
import { EmptyState, EntryList, ErrorState, PendingState, RetryableError } from "@/components/uiStates";
import { RUN_STATUS_LABEL, runTiming } from "./IngestionRegisters";

// Every command here changes what the console payload says, so every one refetches it.
function useConsoleRefresh() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["dashboard", "admin"] });
}

// #49: the clustering pass, which turns Unclustered Articles into Stories. Its command
// sits on the register rather than on a row, because there is one pass over the whole
// corpus and nothing to name. ADR-0026: history is read from Postgres, so this register
// renders whether or not the worker is running.
export function ClusteringRunsRegister({ runs }: { runs: ClusteringRunSummary[] }) {
  const refresh = useConsoleRefresh();
  const cluster = useMutation({ mutationFn: runClustering, onSuccess: refresh });

  return (
    <DashboardRegister
      heading="Clustering runs"
      folio={`${runs.length} most recent`}
      command={
        <button type="button" disabled={cluster.isPending} onClick={() => cluster.mutate()}>
          {cluster.isPending ? "Queueing…" : "Run clustering"}
        </button>
      }
    >
      {cluster.error && <ErrorState>{cluster.error.message}</ErrorState>}
      {cluster.isSuccess && (
        <PendingState>
          Clustering queued. The pass runs hourly; a queued run appears below once the worker has executed it — start
          it with <code>uv run tessera clustering-worker</code> in <code>server/</code>.
        </PendingState>
      )}
      {runs.length === 0 ? (
        <EmptyState>
          <p>
            Clustering has not run yet. Until it does, ingested reporting stays Unclustered — held, but invisible to
            browse and search.
          </p>
        </EmptyState>
      ) : (
        <EntryList>
          {runs.map((clusteringRun) => (
            <RegisterRow
              key={clusteringRun.id}
              name={`Clustering pass · ${RUN_STATUS_LABEL[clusteringRun.status]}`}
              note={`${runTiming(clusteringRun)}${
                clusteringRun.errorSummary ? ` · ${clusteringRun.errorSummary}` : ""
              }`}
              meta={[
                { term: "Embedded", value: clusteringRun.embedded },
                { term: "Considered", value: clusteringRun.considered },
                { term: "Assigned", value: clusteringRun.assigned },
                { term: "Held", value: clusteringRun.heldForReview },
                { term: "Seeded", value: clusteringRun.seeded },
                // Chapter 07 item 4: lands on the Stories this run seeded, filtered
                // server-side by the run id the Story already carries.
                {
                  term: "New Stories",
                  value: clusteringRun.storiesCreated > 0 ? (
                    <Link href={`/stories?clusteringRunId=${clusteringRun.id}`}>{clusteringRun.storiesCreated}</Link>
                  ) : (
                    clusteringRun.storiesCreated
                  ),
                },
                { term: "Unclustered", value: clusteringRun.unclustered },
              ]}
            />
          ))}
        </EntryList>
      )}
    </DashboardRegister>
  );
}

// #50: the band beneath the auto-accept threshold, as a queue rather than a ledger —
// every row is a decision only a person can make, and until they make it the Article is
// invisible to every reader. Its own request, so it states its own loading, refusal,
// empty and populated treatments inside the register.
//
// #100: the queue paginates, because the header's "31 awaiting a decision" against ten
// rows with no way to reach the rest reads as lost data. Local page state rather than a
// URL param: this register lives inside the Admin console, not at a route of its own,
// so there is no address to share and no back/forward to honour — a filter change is
// the thing a URL param is for, and a page turn is not a filter change.
export function ClusteringReviewRegister() {
  const refresh = useConsoleRefresh();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const review = useQuery({
    queryKey: ["clustering", "pending", page],
    queryFn: () => getPendingAssignments({ page }),
  });
  // A decision changes the queue *and* the console: accepting adds a member to a Story,
  // which moves the publisher and Story counts the other registers state.
  const decide = useMutation({
    mutationFn: ({ articleId, decision }: { articleId: string; decision: AssignmentDecision }) =>
      decidePendingAssignment(articleId, decision),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["clustering", "pending"] });
      void refresh();
    },
  });
  // #100: a decision removes its row, so the last page can shrink to nothing under the
  // page the register is on — clamped here rather than inside Pagination, because it is
  // the queue that changed, not the reader's position in it. An effect rather than a
  // render-time setPage, which would flip state mid-render.
  useEffect(() => {
    if (review.data && page > review.data.totalPages) setPage(review.data.totalPages);
  }, [review.data, page]);

  return (
    <DashboardRegister
      heading="Clustering review"
      folio={review.data ? `${review.data.total} awaiting a decision` : "Pending Story Assignments"}
    >
      {review.isPending && <PendingState>Loading the review queue…</PendingState>}
      {review.isError && (
        <RetryableError
          message={review.error.message}
          onRetry={() => void review.refetch()}
          retrying={review.isFetching}
        />
      )}
      {decide.error && <ErrorState>{decide.error.message}</ErrorState>}
      {review.data &&
        (review.data.items.length === 0 ? (
          <EmptyState>
            <p>
              Nothing is waiting on a decision. Clustering holds an Article here when its best Story is a close call
              rather than a clear match.
            </p>
          </EmptyState>
        ) : (
          <>
            <EntryList total={review.data.total}>
              {review.data.items.map((proposal) => {
                const deciding = decide.isPending && decide.variables?.articleId === proposal.id;
                return (
                  <RegisterRow
                    key={proposal.id}
                    // Not a link, unlike a Story row: a pending Article has no record
                    // page — the API refuses it for the same reason this queue exists.
                    // Its publisher and date are the row's own address instead.
                    name={proposal.title}
                    note={`${proposal.publisher.name} · ${new Date(proposal.publishedAt).toLocaleString()}`}
                    meta={[
                      { term: "Score", value: proposal.score?.toFixed(2) ?? "unscored" },
                      {
                        term: "Proposed Story",
                        // The Story *is* readable — it has accepted members — so a
                        // reviewer can open what the proposal claims this reporting
                        // belongs to before deciding.
                        value: <Link href={`/stories/${proposal.proposedStory.id}`}>{proposal.proposedStory.title}</Link>,
                      },
                      { term: "Category", value: proposal.proposedStory.category },
                    ]}
                    action={
                      <>
                        <button
                          type="button"
                          disabled={deciding}
                          onClick={() => decide.mutate({ articleId: proposal.id, decision: "accept" })}
                        >
                          Accept
                        </button>
                        <button
                          type="button"
                          disabled={deciding}
                          onClick={() => decide.mutate({ articleId: proposal.id, decision: "reject" })}
                        >
                          Reject
                        </button>
                      </>
                    }
                  />
                );
              })}
            </EntryList>
            <Pagination envelope={review.data} onGoToPage={setPage} />
          </>
        ))}
    </DashboardRegister>
  );
}

// #52: the correction the review queue cannot make. A proposal is about one Article;
// this is about two Stories an operator has read and judged to be one event. A command
// form rather than a register of rows, because the thing being acted on is a pair the
// operator chooses — there is no row to hang it on.
//
// The picker is the shared SearchablePicker (chapter 07 item 6) rather than the two
// bare selects this form used to draw over the 50 newest Stories: a merge involving an
// older Story could not be expressed at all, which was a functional gap and not only a
// pagination one. Results page server-side through the stories route, typed to filter
// by title, and the chosen Story shows as a chip.
export function StoryMergeRegister() {
  const refresh = useConsoleRefresh();
  const queryClient = useQueryClient();
  const [survivor, setSurvivor] = useState<StorySummary | null>(null);
  const [merged, setMerged] = useState<StorySummary | null>(null);
  // A merge changes the Stories the picker offers, the counts the console states, and
  // any proposal that named the Story that is gone — so all three are refetched. The
  // Story merged away is cleared from the selection because it no longer exists; the
  // survivor stays selected, since it does.
  const merge = useMutation({
    mutationFn: () => mergeStories(survivor!.id, merged!.id),
    onSuccess: () => {
      setMerged(null);
      void queryClient.invalidateQueries({ queryKey: ["stories"] });
      void queryClient.invalidateQueries({ queryKey: ["clustering", "pending"] });
      void refresh();
    },
  });

  return (
    <DashboardRegister
      heading="Story merge"
      folio="Two Stories, one event"
    >
      {merge.error && <ErrorState>{merge.error.message}</ErrorState>}
      {/* Done, not queued — a merge is executed in the request, unlike every other
          command on this console. Same stated-note treatment because it is the same kind
          of line: what the command did, said where it was fired, and announced
          (role="status") for a reader who cannot see the registers around it refresh. */}
      {merge.isSuccess && (
        <PendingState>
          Merged. {merge.data.movedArticles} Article
          {merge.data.movedArticles === 1 ? "" : "s"} moved to the surviving Story, and the emptied Story is gone.
        </PendingState>
      )}
      <form
        className="filter-register"
        aria-label="Merge two Stories"
        onSubmit={(event) => {
          event.preventDefault();
          merge.mutate();
        }}
      >
        {/* The survivor first, in reading order: what is kept, then what is folded
            into it. Both pickers search the same index — the server refuses the pair
            that names one Story twice, and the button does not offer it. */}
        <SearchablePicker<StorySummary>
          lookupKey="merge-stories"
          label="Surviving Story"
          placeholder="Type a Story title…"
          selected={survivor}
          onSelected={setSurvivor}
          fetchPage={(q, page) => getStories({ q, page, sort: "lastUpdatedAt:desc" })}
          describe={(story) => story.title}
        />{" "}
        <SearchablePicker<StorySummary>
          lookupKey="merge-stories"
          label="Merged into it"
          placeholder="Type a Story title…"
          selected={merged}
          onSelected={setMerged}
          fetchPage={(q, page) => getStories({ q, page, sort: "lastUpdatedAt:desc" })}
          describe={(story) => story.title}
        />{" "}
        <div className="entry-action">
          <button
            type="submit"
            disabled={merge.isPending || !survivor || !merged || survivor.id === merged.id}
          >
            {merge.isPending ? "Merging…" : "Merge"}
          </button>
        </div>
      </form>
    </DashboardRegister>
  );
}
