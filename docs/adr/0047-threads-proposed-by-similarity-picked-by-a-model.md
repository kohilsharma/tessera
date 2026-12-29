# 47. Threads: similarity proposes, a model picks, nobody approves each one

Date: 2026-12-29
Status: Accepted; the pick is built and measured, and missed its bar twice on 2026-12-29 (#274: 7 of 9 picks
right, then 24 of 27 with a stricter prompt and new Stories; nine of ten needed. Found: 7 of 11, then 24 of 27; half needed). Readers see no Thread until the founder decides what comes next
Depends on: ADR-0026 (clustering and its one threshold), ADR-0033 and ADR-0045 (hosted synthesis models)
Amends: ADR-0020 (following a Story inside Tessera; notifications stay cut)

## Context

Spec 05 shows what came before a piece of news. One Story cannot carry that: of 204 real Stories in the
development database on 2026-12-29, 122 have all their reporting on one day, 77 on two days and 5 on three or
four. What a reader thinks of as one long affair is usually several Stories.

Clustering will not join them, and should not. Its threshold is 0.85, tight on purpose (ADR-0026). A lower
threshold does not separate them either. In the 63 Stories first seen from 16 to 24 December, one reader
marked 11 as clearly continuing an earlier Story. Those pairs scored from 0.64 to 0.89, while unrelated pairs
reached 0.69.

## Decision

**A Thread is a stored group of Stories in date order, and a Story is in at most one.** It never changes
Article membership, a centroid or a Story's title.

**Strict meaning.** The later Story continues the same affair. The same country, person or topic is not enough.
A Thread says what came before, never that one Story caused another.

**Similarity proposes, a model picks.** For each new Story, the nearest earlier Stories go to the synthesis
model, which names the one it continues, or none. The new Story joins that one's Thread, or the two start one.
An answer outside the proposed list is refused. If the call fails, the Story has no Thread, and nothing on
screen claims one.

**Measured before it is shown.** A list marked by hand comes first, with links that should be found and pairs
that should not. The picker goes live only when it passes a bar set before the run.

**No daily approval.** The landing page's Edition is chosen by rules from Threads and Stories that are not
Grave. An Admin can take a choice off the page, which then shows the one before it, and can remove a Story from
its Thread for good.

**Words on a Thread.** Each step has a short headline from the model, a label like a Story's title. Code refuses
one that holds a name or number missing from the Story's own headlines. Under it stands a real headline with its
outlet and link. No sentence is generated there: that would be a claim, and claims need a frozen EvidenceSet
(ADR-0027).

## Considered options

- **A lower similarity threshold.** The scores above overlap, so it would either miss real links or invent some.
- **An Admin puts Threads together.** The most reliable, but it is a daily job, and the page goes stale without it.
- **Wait for Story Milestones (spec 03).** They date events inside a Story. They do not link two Stories.

## Consequences

- One more short model call per new Story, on the same provider that names Stories.
- Wrong links will happen. They cost a reader's trust, so the strict rule prefers a missing link to a wrong one.
- A Story merge has to carry the Thread and the follows to the surviving Story, and an unmerge has to put them
  back.
- A Thread can grow past five Stories. A page shows five.
