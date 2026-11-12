"use client";

import { useRef, type ReactNode } from "react";
import { Popover } from "@base-ui-components/react/popover";
import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { getMe, makeFlashcards, type Analysis, type AnalysisClaim, type ClaimType, type EvidenceRow } from "@/api/client";
import { citationLabel } from "./CitationChip";
import styles from "./analysisRegister.module.css";

// Ported from frontend/src/components/analysisRegister.tsx (S01-10). One rendering of a cited analysis, for the
// two records that carry one: the Story it was written about and the Brief a reader saved it into (S01-17).
// Shared because a saved analysis is the *same* analysis.
//
// It reads differently under the two Lenses, off the analysis's own `lens` rather than off the reader.

// The reading order of an analysis: what the reporting agrees on, then where it disagrees, then what only one
// outlet says, then the reader's own Lens.
const CLAIM_ORDER: ClaimType[] = ["consensus", "contradiction", "source_specific", "student_context", "investor_implication"];

// The Investor reading (ADR-0021's differentiator): the agreement/disagreement axis first, then the implication
// that reads off it, and single-source reporting last.
const INVESTOR_CLAIM_ORDER: ClaimType[] = ["consensus", "contradiction", "investor_implication", "source_specific"];

const CLAIM_LABELS: Record<ClaimType, string> = {
  consensus: "Where the reporting agrees",
  contradiction: "Where it disagrees",
  source_specific: "Reported by one outlet only",
  student_context: "Context",
  investor_implication: "Investor implication",
};

// D44: open the frozen words, never replace them with the Article's current text.
function EvidenceCitation({ row, children }: { row: EvidenceRow; children: ReactNode }) {
  const title = useRef<HTMLHeadingElement>(null);
  return (
    <Popover.Root>
      <Popover.Trigger
        nativeButton={false}
        render={<a />}
        className={styles.citation}
        data-evidence-id={row.evidenceId}
      >
        {children}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner sideOffset={8} className={styles.positioner}>
          <Popover.Popup className={styles.popup} initialFocus={title}>
            <Popover.Title ref={title} render={<h3 tabIndex={-1} />}>{row.title}</Popover.Title>
            <Popover.Description>
              Frozen evidence from {citationLabel(row.publisher.name, row.publishedAt)}.
            </Popover.Description>
            <p className={styles.excerpt}>
              {row.excerpt ?? "This Publisher's Terms Class does not permit serving the frozen excerpt."}
            </p>
            <div className="record-actions">
              <Link href={`/articles/${row.articleId}`}>Open Article</Link>
              <Popover.Close>Close evidence</Popover.Close>
            </div>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}

export function CitationRow({ citations }: { citations: EvidenceRow[] }) {
  return (
    <p className="claim-cites">
      {citations.map((row) => (
        <EvidenceCitation key={row.evidenceId} row={row}>
          {citationLabel(row.publisher.name, row.publishedAt)}
        </EvidenceCitation>
      ))}
    </p>
  );
}

// The claim's citations, resolved through the frozen set. An id with no frozen row behind it is not rendered —
// the backend cannot return one, and this is the last place that could put one on screen.
function Citations({ claim, evidence }: { claim: AnalysisClaim; evidence: Map<string, EvidenceRow> }) {
  return (
    <CitationRow
      citations={claim.citations.flatMap((evidenceId) => {
        const row = evidence.get(evidenceId);
        return row ? [row] : [];
      })}
    />
  );
}

// The rows a claim cited, grouped by Publisher for the corroboration count.
function citedByPublisher(claim: AnalysisClaim, evidence: Map<string, EvidenceRow>): EvidenceRow[][] {
  const byPublisher = new Map<string, EvidenceRow[]>();
  for (const evidenceId of claim.citations) {
    const row = evidence.get(evidenceId);
    if (!row) continue;
    byPublisher.set(row.publisher.id, [...(byPublisher.get(row.publisher.id) ?? []), row]);
  }
  return [...byPublisher.values()];
}

// A contradiction's actual polarity, recorded below the prompt and persisted with each citation. Publisher
// grouping alone is not a side: two Publishers may support one position against a third.
function ContradictionSides({ claim, evidence }: { claim: AnalysisClaim; evidence: Map<string, EvidenceRow> }) {
  if (!claim.citationSides) {
    return (
      <>
        <p className="claim-note">This earlier analysis did not record which citation was on each side</p>
        <Citations claim={claim} evidence={evidence} />
      </>
    );
  }
  return (
    <ul className="claim-sides">
      {claim.citationSides.map((side) => (
        <li key={side.relationship}>
          <p className="side-publisher">{side.relationship === "supports" ? "Supports" : "Contradicts"}</p>
          {side.citations.map((evidenceId) => {
            const row = evidence.get(evidenceId);
            if (!row) return null;
            return (
              <p key={row.evidenceId} className="side-cite">
                <span>{row.publisher.name}</span> ·{" "}
                <EvidenceCitation row={row}>
                  {row.title}
                </EvidenceCitation>
              </p>
            );
          })}
        </li>
      ))}
    </ul>
  );
}

// What an agreement is worth, counted in Publishers: the distinct Publishers this claim cited, against the
// distinct Publishers in the whole frozen set. The EvidenceSet collapsed near-identical copy when it was frozen
// (ADR-0027), which is what makes the count worth reading.
function Corroboration({
  claim,
  evidence,
  totalPublisherCount,
}: {
  claim: AnalysisClaim;
  evidence: Map<string, EvidenceRow>;
  totalPublisherCount: number;
}) {
  const cited = citedByPublisher(claim, evidence).length;
  return (
    <p className="claim-note">
      Cited to {cited} of {totalPublisherCount} publisher{totalPublisherCount === 1 ? "" : "s"} in the evidence
    </p>
  );
}

function FlashcardCommand({ generationRunId }: { generationRunId: string }) {
  const me = useQuery({ queryKey: ["me"], queryFn: getMe });
  const router = useRouter();
  const make = useMutation({
    mutationFn: () => makeFlashcards(generationRunId),
    onSuccess: () => router.push("/study"),
  });

  // Flashcards are the Student's role feature; the API refuses an Investor or Admin too.
  if (me.data?.role !== "student") return null;
  return (
    <>
      <div className="record-actions">
        <button type="button" className="record-command" disabled={make.isPending} onClick={() => make.mutate()}>
          {make.isPending ? "Making flashcards…" : "Make flashcards"}
        </button>
      </div>
      {make.isError && <p className="state-error">Could not make flashcards: {make.error.message}</p>}
    </>
  );
}

export function AnalysisRegister({ analysis }: { analysis: Analysis }) {
  const evidence = new Map(analysis.evidence.map((row) => [row.evidenceId, row]));
  const investor = analysis.lens === "investor_implication";
  const groups = (investor ? INVESTOR_CLAIM_ORDER : CLAIM_ORDER)
    .map((claimType) => ({ claimType, claims: analysis.claims.filter((claim) => claim.claimType === claimType) }))
    // Disagreement is the axis the Investor Lens exists for, so its group is kept even when it is empty and says
    // so: a contradiction the model wrote can be refused for citing one Publisher, and a reader shown nothing
    // cannot tell that from outlets who agree.
    .filter((group) => group.claims.length > 0 || (investor && group.claimType === "contradiction"));

  return (
    <>
      <p className="record-prose">
        Written from {analysis.articleCount} Article{analysis.articleCount === 1 ? "" : "s"} across{" "}
        {analysis.distinctPublisherCount} publisher{analysis.distinctPublisherCount === 1 ? "" : "s"}, frozen when
        this analysis was made. Every claim carries the reporting it rests on.
        {investor &&
          " Near-identical copies of one report were counted once when this evidence was frozen, so these" +
            " publishers are separate reports rather than one wire story repeated."}
      </p>
      <dl className="record-note">
        {groups.map((group) => (
          <div key={group.claimType}>
            <dt>{CLAIM_LABELS[group.claimType]}</dt>
            <dd>
              {group.claims.length === 0 ? (
                <p className="claim-note">No disagreement between these outlets is recorded in this analysis</p>
              ) : (
                <ul className="claim-list">
                  {group.claims.map((claim) => (
                    <li key={claim.id}>
                      <p>{claim.text}</p>
                      {investor && claim.claimType === "contradiction" ? (
                        <ContradictionSides claim={claim} evidence={evidence} />
                      ) : (
                        <Citations claim={claim} evidence={evidence} />
                      )}
                      {investor && claim.claimType === "consensus" && (
                        <Corroboration claim={claim} evidence={evidence} totalPublisherCount={analysis.distinctPublisherCount} />
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </dd>
          </div>
        ))}
      </dl>
      <FlashcardCommand generationRunId={analysis.id} />
    </>
  );
}
