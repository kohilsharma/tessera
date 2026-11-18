"use client";

// Ported from frontend/src/pages/adminRegisters.tsx (S01-21): the clustering ledger, the review queue and the Story merge form,
// unchanged in markup and behaviour. Only the router link (next/link), the import paths and the worker hint (now the Celery
// clustering worker) differ. Each owns its own requests and commands, so a refusal is stated where it happened.
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import {
  decidePendingAssignment,
  getPendingAssignments,
  getStories,
  mergeStories,
  runClustering,
  type ClusteringRunSummary,
  type StorySummary,
} from "@/api/client";
import { DashboardRegister } from "@/components/dashboardArchetype";
import { SearchablePicker } from "@/components/listControls";
import { ErrorState, PendingState } from "@/components/uiStates";
import { useConsoleRefresh } from "./consoleRefresh";
import { PassRunsRegister } from "./PassRunsRegister";
import { ReviewQueueRegister } from "./ReviewQueueRegister";

// #49: the clustering pass, which turns Unclustered Articles into Stories. ADR-0026: history is
// read from Postgres, so this register renders whether or not the worker is running.
export function ClusteringRunsRegister({ runs }: { runs: ClusteringRunSummary[] }) {
  return (
    <PassRunsRegister
      heading="Clustering runs"
      runs={runs}
      trigger={runClustering}
      commandLabel="Run clustering"
      queued={
        <>
          Clustering queued. The pass runs hourly; a queued run appears below once the worker has executed it — start
          it with <code>uv run tessera clustering-worker</code> in <code>server/</code>.
        </>
      }
      empty={
        <p>
          Clustering has not run yet. Until it does, ingested reporting stays Unclustered — held, but invisible to
          browse and search.
        </p>
      }
      pass="Clustering pass"
      meta={(clusteringRun) => [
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
  );
}

// #50: the band beneath the auto-accept threshold. Until somebody decides a row, its Article
// is invisible to every reader (#100: the queue pages, see ReviewQueueRegister).
export function ClusteringReviewRegister() {
  const refresh = useConsoleRefresh();
  const queryClient = useQueryClient();
  return (
    <ReviewQueueRegister
      heading="Clustering review"
      idleFolio="Pending Story Assignments"
      queryKey={["clustering", "pending"]}
      fetchPage={(page) => getPendingAssignments({ page })}
      decide={decidePendingAssignment}
      // A decision changes the queue *and* the console: accepting adds a member to a Story,
      // which moves the publisher and Story counts the other registers state.
      onDecided={() => {
        void queryClient.invalidateQueries({ queryKey: ["clustering", "pending"] });
        void refresh();
      }}
      decisions={[["Accept", "accept"], ["Reject", "reject"]]}
      pending="Loading the review queue…"
      empty={
        <p>
          Nothing is waiting on a decision. Clustering holds an Article here when its best Story is a close call
          rather than a clear match.
        </p>
      }
      row={(proposal) => ({
        // Not a link, unlike a Story row: a pending Article has no record
        // page — the API refuses it for the same reason this queue exists.
        // Its publisher and date are the row's own address instead.
        name: proposal.title,
        note: `${proposal.publisher.name} · ${new Date(proposal.publishedAt).toLocaleString()}`,
        meta: [
          { term: "Score", value: proposal.score?.toFixed(2) ?? "unscored" },
          {
            term: "Proposed Story",
            // The Story *is* readable — it has accepted members — so a
            // reviewer can open what the proposal claims this reporting
            // belongs to before deciding.
            value: <Link href={`/stories/${proposal.proposedStory.id}`}>{proposal.proposedStory.title}</Link>,
          },
          { term: "Category", value: proposal.proposedStory.category },
        ],
      })}
    />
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
