"use client";

// Ported from frontend/src/pages/adminRegisters.tsx (S01-22): the entity resolution ledger and the merge review queue, unchanged in
// markup and behaviour. Only the router link (next/link), the import paths and the worker hint (now the Celery graph worker) differ.
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import {
  decideMergeProposal,
  getMergeProposals,
  runEntityResolution,
  ENTITY_KIND_LABELS,
  type EntityResolutionRunSummary,
  type MergeProposalSide,
} from "@/api/client";
import { GraphLedger } from "@/components/graphRegister";
import { DateStamp } from "@/components/indexArchetype";
import { PassRunsRegister } from "./PassRunsRegister";
import { ReviewQueueRegister } from "./ReviewQueueRegister";

// #66: the entity resolution pass, which promotes the surface names GKG staged into
// Entities and rebuilds their cited co-occurrence edges. One pass over everything, as
// clustering's is, and its history is read from Postgres, so this renders with the
// worker stopped.
export function EntityResolutionRunsRegister({ runs }: { runs: EntityResolutionRunSummary[] }) {
  return (
    <PassRunsRegister
      heading="Entity resolution runs"
      runs={runs}
      trigger={runEntityResolution}
      commandLabel="Run resolution"
      queued={
        <>
          Entity resolution queued. The pass runs hourly; a queued run appears below once the worker has executed it —
          start it with <code>uv run tessera graph-worker</code> in <code>server/</code>.
        </>
      }
      empty={
        <p>
          Entity resolution has not run yet. The GKG Annotations behind the graph are staged against their Articles,
          but no name has been promoted, so there is nothing to read yet.
        </p>
      }
      pass="Resolution pass"
      meta={(resolutionRun) => [
        { term: "Annotations", value: resolutionRun.annotationsRead },
        { term: "Articles", value: resolutionRun.articlesRead },
        { term: "Considered", value: resolutionRun.considered },
        { term: "Promoted", value: resolutionRun.promoted },
        { term: "Below floor", value: resolutionRun.belowFloor },
        { term: "Demoted", value: resolutionRun.demoted },
        // #67, and pairs rather than names: a pass that merges one pair
        // promoted both of its names first, so `Promoted 4 · Merged 1` is the
        // honest reading. Read beside the queue below, which holds what the
        // pass would not commit itself.
        { term: "Merged", value: resolutionRun.merged },
        { term: "Proposed", value: resolutionRun.proposed },
        { term: "Edges", value: resolutionRun.edgesBuilt },
      ]}
    />
  );
}

// One side of a candidate merge: the surface name GDELT reported, what it is cited by,
// and a sample of that reporting. The analysis register's ruled pair (styles.css), which
// exists to make two sides read as two things rather than one run of links — the same
// job here, where the whole decision is whether these two stacks of reporting are about
// one thing.
//
// Each sample opens where it can actually be read, which is what the endpoint's `story`
// label decides — the same reading the neighbourhood's citation drawer takes (#69). The
// graph is firehose-derived (ADR-0028), so most of what it cites has no accepted Story
// membership and therefore no Article record: `/articles/:id` 404s exactly those rows.
// Story-backed reporting opens its record, the rest opens the original at its Publisher,
// which is the only place there is to read it.
function ProposalSide({ role, side }: { role: string; side: MergeProposalSide }) {
  return (
    <li>
      <p className="side-publisher">
        {role} · {side.canonicalName} · {side.articleCount} Article{side.articleCount === 1 ? "" : "s"}
      </p>
      {side.articles.length === 0 ? (
        // Honest rather than empty: the count above is what the pass measured over the
        // whole annotation window, and the sample is drawn from kept edges, which a name
        // at the bound's edge may have none of.
        <p className="claim-note">No kept edge behind this name, so there is nothing to sample</p>
      ) : (
        side.articles.map((article) => (
          <p key={article.id} className="side-cite">
            <span>
              <DateStamp iso={article.publishedAt} />
            </span>{" "}
            ·{" "}
            {article.story ? (
              <Link href={`/articles/${article.id}`}>{article.title}</Link>
            ) : (
              <a href={article.url} target="_blank" rel="noreferrer">
                {article.title}
              </a>
            )}
          </p>
        ))
      )}
    </li>
  );
}

// #67: the band beneath the automatic merge bar, the same shape clustering's review queue
// has one register above — a threshold with a band under it, decided by a person,
// remembered afterwards. Every row is a pair the pass would not fold itself, and until
// somebody decides it the pair stays two Entities in the graph.
//
// Which name survives is not the Admin's to choose here: the pass fixed it on the more
// reported side, so the row states the fold rather than offering an orientation.
export function EntityMergeReviewRegister() {
  const queryClient = useQueryClient();
  return (
    <ReviewQueueRegister
      heading="Entity merge review"
      idleFolio="Candidate merges"
      queryKey={["graph", "merge-proposals"]}
      fetchPage={(page) => getMergeProposals({ page })}
      decide={decideMergeProposal}
      // Only its own queue is refetched, unlike clustering's review: a decision here changes
      // the graph, and nothing on this console states the graph — the run rows above are
      // history, and history does not change because a name was folded after the fact.
      onDecided={() => queryClient.invalidateQueries({ queryKey: ["graph", "merge-proposals"] })}
      decisions={[["Accept", "accept"], ["Refuse", "refuse"]]}
      pending="Loading the candidate merges…"
      empty={
        <p>
          No candidate merge is waiting on a decision. A pass holds a pair here when two names are close enough to
          be one thing but not close enough to fold without somebody looking.
        </p>
      }
      // The corpus this queue read, in the words and the register the two reader graph
      // surfaces state it in (components/graphRegister). AGENTS.md exempts the graph's
      // read seam from the membership join on the condition that every surface drawing it
      // says which corpus it read, and a reviewer folding two names is reading the
      // firehose rather than the Curated Corpus alone. Above the queue, so it is stated in
      // the empty state too — where "nothing is waiting" is a fact about that corpus.
      above={(queue) => <GraphLedger retainedDays={queue.retainedDays} />}
      row={(proposal) => ({
        // The decision, not the pair: an Entity has no record page of its own
        // yet, and the two names are stated again below with the reporting
        // that is the whole of what this rests on.
        name: `Fold “${proposal.merged.canonicalName}” into “${proposal.survivor.canonicalName}”`,
        body: (
          <ul className="claim-sides">
            <ProposalSide role="Kept" side={proposal.survivor} />
            <ProposalSide role="Folded in" side={proposal.merged} />
          </ul>
        ),
        meta: [
          { term: "Similarity", value: proposal.similarity.toFixed(2) },
          // The kind both names share, stated once: two names that look
          // identical are two different things when their kinds differ, and
          // `Ford` the person is never folded into `Ford` the company.
          { term: "Kind", value: ENTITY_KIND_LABELS[proposal.kind] },
        ],
      })}
    />
  );
}

