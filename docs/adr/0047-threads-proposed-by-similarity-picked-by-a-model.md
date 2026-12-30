# 47. Threads: similarity proposes, a model picks, nobody approves each one

Date: 2026-12-29
Status: Accepted and built: each clustering pass joins new Stories (#275), and readers see their Threads. The bar is still open. With one
question per Story the pick missed it twice on 2026-12-29 (#274: 7 of 9 picks right, then 24 of 27; nine of ten needed. Found: 7 of
11, then 24 of 27; half needed). It now asks in three orders (below). The founder decided the same day that its test on new Stories
holds up neither #275 nor a release: it is on the list in #287, to be done before anybody is invited
Depends on: ADR-0026 (clustering and its one threshold), ADR-0033 and ADR-0045 (hosted synthesis models)
Amends: ADR-0020 (following a Story inside Tessera; notifications stay cut), ADR-0026 (the naming call
also returns a short headline and whether the Story is Grave; naming is no longer the one step of a pass that isn't deterministic)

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
model with titles and dates. The new Story joins the Thread of the one it continues, or the two start one. An
answer that doesn't label exactly the proposed list is refused. If a call fails, the Story has no Thread, and
nothing on screen claims one.

**The model labels, code picks, and a link must survive the order of the list.** The model gives every proposal one
of five labels: same event, follow-up, reaction, same topic, unrelated. The first three make a link. It is asked
again with the list farthest first and oldest first, and only a link that each order repeats counts. The strongest
label wins, then the nearest Story. Most Stories need one call, because the first answer leaves no link.

**Measured, but shown before it passes.** A list marked by hand comes first, with links that should be found and pairs
that should not, and a bar set before the run. At first the picker was to go live only after passing it. Since 2026-12-29 it goes live
without: until the test in #287, about one link in ten may be wrong, and an Admin's removal is what corrects it.

**Stored as one id.** Stories that share a `threadId` are a Thread; it has no row of its own. So a Thread that a merge or a removal leaves
with one Story is gone for every reader without anything to clean up, and an unmerge brings it back.

**Asked once.** A Story keeps when it was answered about. A failed call is tried again by later passes for 48 hours. A Story an Admin removed
is neither asked about again nor offered to another Story, so the wrong link can't come back the other way round. That also gives up a right
one, should a later Story really continue it. A merge doesn't put it back either: a removed Story takes no Thread from one merged into it, and
the merged Story gets its own back when it is unmerged.

**No daily approval.** The landing page's Edition is chosen by rules from Threads and Stories that are not
Grave. An Admin can take a choice off the page, which then shows the one before it, and can remove a Story from
its Thread for good.

**Words on a Thread.** Each step has a short headline from the model, a label like a Story's title. Code refuses
one that holds a name or number missing from the Story's own headlines. Under it stands a real headline with its
outlet and link. No sentence is generated there: that would be a claim, and claims need a frozen EvidenceSet
(ADR-0027).
The Story page in its old look shows the label with a date and a Publisher count, without that headline. It comes with the new look, in the
second release of epic #273.

## Considered options

- **A lower similarity threshold.** The scores above overlap, so it would either miss real links or invent some.
- **An Admin puts Threads together.** The most reliable, but it is a daily job, and the page goes stale without it.
- **Wait for Story Milestones (spec 03).** They date events inside a Story. They do not link two Stories.
- **One question, "which one does it continue?".** What missed the bar. It has to weigh eight Stories and choose at
  once, and it links Stories that share a topic or an occasion.
- **A second question about the chosen pair, with or without real headlines.** Compared on 2026-12-29 over the 304
  marked Stories and 75 single Articles, in every combination of six list orders. One order: 90% right, 78% found.
  One order and a check: 92 to 94%, 71%. Three orders that agree: 95%, 74%. Both: 95 to 96%, 67 to 68%. The orders
  do as well as the check and need no second prompt and no Article text. These gaps are small for the sample.
- **An approximate index for the proposals.** Not needed yet: comparing with every Story took 0.07 seconds at
  10,000 Stories and 0.9 at 100,000. After that the HNSW index works, with pgvector's iterative scan on: it then
  found all 257 proposals for 60 of 7,479 real Article vectors, and 255 with it off.

## Consequences

- One to three more short model calls per new Story, on the same provider that names Stories: about $0.0003 for a
  Story with proposals, at the peak price. The number doesn't grow with the corpus.
- A changed model, embedding model or prompt has to pass `tessera thread-acceptance` again, on Stories it was not tuned
  on. The 0.60 floor belongs to the embedding model.
- Wrong links will happen. They cost a reader's trust, so the strict rule prefers a missing link to a wrong one.
- A Story merge has to carry the Thread and the follows to the surviving Story, and an unmerge has to put them
  back.
- A Thread can grow past five Stories. A page shows five.
