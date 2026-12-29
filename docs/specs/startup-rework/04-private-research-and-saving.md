# 04. Private research and saving

Master story IDs covered/reused: 24-34.

Prerequisites: stages 01-03 preserve the existing runtime behavior and establish usable, date-aware, provenance-aware evidence and supported Story intelligence. The M2 source exit rubric and M3 support/publication method are declared and evaluated before this stage relies on their outputs. Before any signed-in private or costly function is exposed, invitation-only admission must already require a verified identity mapped to an admitted, active local Tessera UUID and local role. Authentication alone does not grant access. This spec does not choose a database schema or authorize implementation.

Deliverable and exit gate: a Student can ask a bounded question across eligible real accepted Stories, inspect a cited answer and its limits, save it as a private owned IntelligenceBrief, reopen the exact frozen version with personal notes, and deliberately create a refreshed version. One-Story GenerationRun/Lens behavior and existing Briefs remain valid.

Handoff to 05: a stable research, evidence, source and saved-work contract that the reader can present without designing around speculative retrieval output; real content and representative interactions are ready for the editorial exploration.

## Problem Statement

Story analysis answers one shared question under one Story and one Lens. Students also need to investigate questions that cross Stories, dates, Entities and sources, and retain what they learned. Treating this as another Story generation would falsely combine event identity, change shared generation behavior, and make ownership unclear. Returning a plausible answer is insufficient: retrieval can find relevant passages that do not actually support a claim, and retained reporting is not a complete historical archive.

The product must keep shared, real reporting distinct from synthetic fixtures and the retained graph firehose. A citation that resolves to an Article does not make it eligible evidence. Private questions, notes and owner-specific results also cannot enter a cache shared with other readers.

## Solution

Provide one intentional hybrid retrieval-to-answer path over retained, eligible evidence attached to real accepted Stories. Scope candidates and answer framing by relevant date, Story, Entity and source context. Use keyword and semantic retrieval together, deduplicate and select a bounded evidence window, then freeze the exact passages, dates, origins and source versions used. Each displayed factual claim must cite and be supported by that frozen set. If support is thin, dates conflict, evidence disagrees, the requested period predates retained evidence, or the retrieval window is incomplete, say so at the relevant claim or answer rather than completing a story by inference.

Answer current and historical questions from evidence Tessera retained. Publication date, event date and observation/update date remain distinct. Later reporting may establish an earlier event date when it says so; it cannot establish that Tessera had observed that report at the time. Exact reconstruction of all reporting visible at an arbitrary past instant is outside the initial contract.

Research is separately owned. Saving binds a Student's cross-Story answer, its frozen evidence and personal notes to an IntelligenceBrief, extending the existing Story-based Brief without making Story ownership personal. Existing Story Briefs continue to reference their GenerationRun. Refresh is explicit and creates a distinguishable new version; it does not overwrite the saved evidence or notes. New reporting, corrections, and a continuing dispute have different meanings and must not be collapsed into one generic stale flag.

## User Stories

1. As a Student, I want to ask one question across relevant Stories, Entities and dates, so that I can investigate a subject that does not fit one Story.
2. As a Student, I want each answer claim tied to exact dated reporting, so that I can inspect what supports it.
3. As a Student, I want source origin, Publisher, Article date and Story context visible where they affect meaning, so that a source match is not mistaken for independent confirmation.
4. As a Student, I want conflicting accounts and meaningful gaps stated, so that an incomplete corpus does not become a complete-sounding answer.
5. As a Student, I want a historical answer to distinguish event, publication and observation dates, so that later evidence is not presented as contemporaneously known.
6. As a Student, I want date, Story, Entity and source scoping to constrain retrieval, so that similar wording from an unrelated event does not answer my question.
7. As a Student, I want my question and notes kept private, so that they do not appear in another user's answer or ordinary shared cache.
8. As a Student, I want to save a research answer as an owned IntelligenceBrief, so that I can revisit a useful result.
9. As a Student, I want a Brief to retain its exact frozen evidence and my personal notes, so that later ingestion or analysis cannot silently rewrite it.
10. As a Student, I want to refresh a Brief deliberately, so that I decide when newer evidence becomes a new saved version.
11. As a Student, I want a save or refresh failure reported honestly, so that an unfinished write is not shown as complete.
12. As a Student, I want corrections and later developments distinguished on saved work, so that a once-accurate dated answer is not treated as a current error.
13. As an Admin, I want the source and retrieval basis of a questioned answer inspectable, so that I can correct unsupported current output without rewriting past saved work.

## Implementation Decisions

### Eligibility, evidence and retrieval

Every candidate must be attached to a real accepted Story through the shared accepted-membership rule and pass source-use eligibility. Exclude metadata-only evidence from factual support. Exclude the Curated Corpus from live news answers, research evidence, and source-coverage success counts, even if its fixture Story is accepted. Preserve fixtures for isolated testing and existing parity. Do not use raw retained firehose text or the legacy graph's deliberate firehose-derived view as a shortcut into research. ADR-0029's labeled mixed-corpus Entity-resolution allowance remains a graph exception, not RAG eligibility. A live Story still follows the existing two-Article, two-distinct-Publisher formation floor; distinct Publisher IDs alone do not prove independent reporting.

Hybrid retrieval must preserve hard scope constraints before ranking: requested time range and the relevant Story/Entity/source context narrow candidate evidence; similarity alone cannot override them. A bounded selection is acceptable only if the answer declares the window and its limits where those affect interpretation. Avoid promising exhaustive results over all retained evidence. Keep lexical retrieval usable if paid semantic work is paused or unavailable.

The evidence freeze records stable citation identity, exact passage bytes, source/version provenance and the dates required to explain its use. A source correction must not mutate a prior EvidenceSet. The source-revision contract from M2 governs changed text at the same canonical Article URL and same Analysis Text Mode; do not substitute a newer timestamp or weaker text for better retained evidence. A citation ID that resolves is necessary but does not prove semantic support. Use the evaluated M3 claim-support method for research claims, including dates, negation, qualifications, copied reporting and evidence-window truncation.

### Generation, privacy and cost

Keep `runGeneration` semantics intact: one shared Story, one current GenerationRun per Lens, and no research answer fabricated as a Story or inserted into a Story's shared run. Research is an explicit personal action with owner-scoped retrieval and storage. Check active local admission, UUID and role before retrieval or provider calls. The invitation gate is an earlier prerequisite, not deferred to final launch review.

Do not put private questions, notes, or owner-specific answers in shared content-hash caches, public responses, provider-independent logs, or another user's retrieval context. Shared Article/evidence preparation may reuse safe, non-private work by stable content identity; any query-derived private output stays owner-scoped. Logs should carry only what is needed to investigate failures and cost, with access limited to operators.

Record the embedding model identity and vector-space identity used for each indexed/query path. A text-model or compatible endpoint change requires compatibility, support-quality and actual route-cost checks; it does not change frozen evidence. A different embedding model is a different vector space even at the same dimensions and needs a versioned backfill, retrieval comparison and query cutover with its one-time cost measured. Never silently switch to a cheaper per-million-token assumption or claim a reranker improves results without a measured comparison. Extra agent orchestration is not a requirement.

Reserve an upper bound before paid work, bound input/output and retries, and reconcile actual use. Treat unknown provider outcomes as pending reconciliation rather than blindly retrying and risking duplicate charges. Custom work may pause at its allowance while shared news and already saved work remain usable. Numerical allowances are derived from measured costs and the selected private operating annex; they are not specified here.

### Sign-in continuation

A signed-out reader choosing research, save or refresh returns after sign-in as an admitted active user to the relevant Story/question/task context. Preserve that chosen context without adding global reading history or exposing private question/notes through public responses. No retrieval, provider call, save success or completed refresh is claimed before the required identity/admission/owner and allowance checks. An uninvited or disabled identity remains denied; sign-in does not create a bypass. Coordinate the observable return flow with 05.

### Owned IntelligenceBriefs and history

Extend the existing owned Brief concept to reference either an existing Story-generation snapshot or a saved cross-Story research snapshot, without changing old references or making Stories user-owned. Define the logical relation, ownership checks and version semantics before implementation, but do not preselect DDL. A Brief version retains its own question/context, frozen cited evidence, answer and notes as needed to make the saved understanding interpretable. Personal notes are user-authored material, never verified evidence, never a shared source and never support for product claims.

A refresh creates a new identifiable saved state only after persistence succeeds. The earlier state remains available and distinguishable. New development can leave the old dated answer accurate; a factual correction can make a cited claim unreliable and should attach correction context to affected views; unresolved disagreement remains attributed disagreement. The system may offer refresh but cannot silently replace the old answer or its evidence. Failure must leave the old saved state intact and tell the Student that the requested write did not complete.

## Testing Decisions

Use a bounded, predeclared diagnostic from the M2 source rubric and M3 support rubric. Include answerable and expected-refusal questions across the agreed India/world topics; copied reporting, conflicting reports, missing history, ambiguous Entity names, date confusion, metadata-only and synthetic lookalike fixtures. Keep failed cases in the denominator. Verify the same fixture cannot support live news or research or count as real-source coverage.

Check that filters constrain retrieval before ranking; a highly similar out-of-date or wrong-Story passage must not displace an in-scope source. Inspect actual frozen passages rather than unseen full bodies. Include a valid citation to unsupported wording, a wrong date, negation, a truncated qualification and several outlets repeating one underlying report. Verify honest refusal does not itself satisfy coverage.

Exercise each retrieval path with paid semantic work available, unavailable and at its limit; verify lexical search and healthy shared reading remain. Check reservation, concurrent requests, retry and unknown provider result reconciliation, including actual route-cost recording and embedding-space identity. A cost worksheet must use the selected providers and measured workloads rather than assumed token rates.

Test a signed-out reader choosing a private action, signing in as an admitted user and resuming that context without a falsely completed save/provider action. Repeat with uninvited and disabled identities and check denial.

As two users, test private query/result isolation and owner filters before any provider call or persistence. Try unauthenticated, authenticated-but-uninvited, disabled, and another owner's UUID against research, save and refresh. Confirm private notes do not enter shared caches or ordinary logs.

Save, reopen, refresh and fail a write. Compare evidence bytes/hash and note contents before and after later ingestion, a source correction and newer analysis. Confirm each saved version remains attributable and owner-bound; verify a failed refresh leaves the previous version intact. Preserve legacy Story Briefs and GenerationRuns.

## Out of Scope

No exact reconstruction of Tessera's complete observed state at an arbitrary past time; no complete archive-depth or historical-coverage promise; no Story ownership; no weakening of citation/support checks; no RAG over synthetic corpus or the firehose graph shortcut; no public or cross-user private-answer cache; no automatic overwrite or background refresh of saved Briefs; no prescribed SQL schema, new database, agent framework, fixed model, fixed quality percentage, or unmeasured reranker; no new notification/share/preferences product.

## Further Notes

Public decisions: [ADR-0038](../../adr/0038-student-first-product-and-free-alpha.md), [ADR-0039](../../adr/0039-saved-research-and-date-aware-history.md), [ADR-0041](../../adr/0041-product-targets-and-student-intelligence.md), [ADR-0026](../../adr/0026-clustering-one-knob-no-singleton-stories.md), [ADR-0027](../../adr/0027-generation-partial-acceptance-no-escalation-ladder.md), [ADR-0029](../../adr/0029-curated-corpus-closed-to-clustering-open-to-resolution.md), and [ADR-0032](../../adr/0032-rights-policy-licensed-by-default.md). These retain current constraints until a reviewed decision changes them.

Local context required, unavailable in a clean clone: `full-product-spec.md` (reviewed master; do not edit), `astra-spec-review-2026-10-25.md` (final correction verification), `current-plan.md`, `reader-journey.md`, `data-evidence-contract.md`, `research-register.md`, `decision-chronology.md`, `build-plan.md`, `specs-context-guide.md` (relevant private stage/cost context), `alpha-cost-envelope-2026-10-25.md`, and `fixed-cost-recheck-2026-10-25.md`. A private operating annex is required locally for actual budget caps and founder-time constraints; those personal values do not belong in this tracked specification. Research notes are evidence lineage, not independent authorization or proof of production suitability.

This spec records a buildable contract, not an implemented capability. No source coverage, retrieval quality, provider policy, cost, or readiness result is claimed.

**Changed by stage 05 (2026-12-29, [#273](https://github.com/kohilsharma/tessera/issues/273)).** Stage 05 runs before this one,
so the "Handoff to 05" above is history: this stage builds its own screens in the style of ADR-0046, including the landing
page's "Just ask." and the entry to research from a Story. Follow (stage 05) marks what is new in a Story; it saves nothing.
