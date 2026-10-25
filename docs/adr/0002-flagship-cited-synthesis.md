# 2. Flagship = frozen-evidence cited synthesis; entity graph deferred

Date: 2026-07-25
Status: Accepted — but the "entity graph deferred" half is **superseded by ADR-0019**
(the graph is un-deferred as a GKG-backed, bounded Phase-3.5 feature; the cited-synthesis
flagship decision below still stands).
Amended 2026-09-08 (chapter 04, `docs/archive/course/plans/04-reading.md` item 5): the pipeline's owned
endpoint is recorded below as it now is — a Brief is one Story plus the generation it
froze, never a bag of pinned Articles.

## Context

v3 carries two candidate flagship differentiators competing for the same limited effort
budget: (A) frozen-evidence cited multi-source synthesis, and (B) an entity/relationship
knowledge graph with Cytoscape/Neo4j. Solo + 8 weeks + course-first scope (ADR-0001) can
finish exactly one to demo quality.

## Decision

Commit to **(A) frozen-evidence cited synthesis** as the finished flagship. Defer (B).

Flagship A pipeline: ingest → cluster into Stories → select + freeze EvidenceSet →
structured generation → **backend citation validation** → Student/Investor lenses →
owned IntelligenceBrief.

**Brief composition (amended 2026-09-08).** The owned IntelligenceBrief at the end of
that pipeline is **one Story plus the generation it froze**: `storyId` (not null, FK to
`stories`, cascade) and a nullable `generationRunId` into a run of that same Story. The
`brief_articles` join table — which pinned arbitrary Articles up to a capacity and was
the original shape of this ADR's "owned Brief" — is dropped (migration
`1755777000000`; the demo rows built the old way were deleted rather than migrated,
because inferring a Story from a bag of pinned Articles is lossy and can pick wrong).

`articleCapacityLimit` survives the join table's death because the course grades the
owned entity on carrying a capacity; it is repurposed as the cap on how many evidence
rows the Brief's frozen generation may carry, and the UI labels it "evidence rows". A
Brief's Story is fixed when the Brief is made (PATCH refuses a `storyId`), and a Brief
can only freeze an analysis of its own Story. Freezing keeps the Brief's claims as they
were while its Story goes on being analysed — that is the whole point of the freeze.

## Rationale

- (A) exercises every rubric line: real business logic, provenance, RBAC on generation,
  the owned core entity, search over results.
- (A) has a crisp viva answer to "how do you prevent hallucinated citations?" — the backend
  only accepts evidence IDs present in the frozen EvidenceSet.
- (B) entity resolution is a precision/recall minefield even for funded teams; a
  wrong-merge-riddled graph demos badly and is hard to defend. High risk, poor demo ROI.
- The composition amendment closes the gap between this ADR's pipeline and the entity
  that sat at its end: a generation already belongs to a Story, so a Brief built on
  pinned Articles contradicted the model the rest of the pipeline committed to. The
  CONTEXT.md glossary had it right all along.

## Consequences

- Entities may appear at most as a bounded, read-only "context" panel, if at all.
- Neo4j is not in the graded build.
- Entity/relation data-model paths remain documented for later addition.
- Retention keeps an Article that a frozen analysis cites; the Brief no longer pins
  Articles itself, so the frozen EvidenceSet's rows are what hold the reporting in place.
