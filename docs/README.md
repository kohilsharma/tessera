# Documentation

For the product rework, start with the [seven ordered specifications](specs/startup-rework/README.md).
Read one spec at a time, its prerequisites and the relevant supporting context. The specs are
reviewed work contracts; stage 01 (the migration) is built, and the later stages are planning destinations.

## Current references

| Document | Use it for |
|---|---|
| [Ordered specifications](specs/startup-rework/README.md) | Product scope, stage order, acceptance and handoffs. |
| [Domain glossary](../CONTEXT.md) | The meaning of Story, Article, EvidenceSet, IntelligenceBrief and other canonical terms. |
| [Architecture decisions](adr/) | Accepted decisions and their recorded supersession. Start product work with ADR-0038 and ADR-0041. |
| [Design contract](../DESIGN.md) | The current interface/tokens that survive migration parity. Spec 05 governs the later redesign. |
| [Project README](../README.md) | What the product does on the FastAPI/Celery/Next.js stack and how to run it. |
| [Architecture diagrams](architecture/) | Recorded data and execution views; recheck them against the implementation when changing that area. |

The implementation runs on the new stack (stage 01, epic #119); the Node course build was removed in #147. The student intelligence extensions in stages 02-07 are planning destinations.
Use the spec's exit evidence to decide when a stage is complete; documentation review alone is
not source-quality, cost, capacity or recovery proof.

## Historical material

The [archive](archive/README.md) holds the completed course plans and dated research reports.
Their old instructions and provider observations are evidence of earlier work, not a second
active roadmap. Original research commits remain in repository history.

Personal operating constraints, raw conversation, local research and detailed agent histories
stay outside published documentation. In the founder's workspace, the ordered-spec index names
the private context guide for those inputs. Existing local course submissions, design sources
and verification evidence remain available where their historical references point.

New documentation should extend the relevant current spec, decision or existing stage record.
Archive superseded plans with a clear pointer instead of creating another competing roadmap.
