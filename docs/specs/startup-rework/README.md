# Tessera rework specifications

Start here for the complete student-first product rework. These are chronological specifications,
not implementation tickets or claims of completed software. Work on one specification at a time
in the default order below. Nothing here authorizes starting implementation, purchasing services
or inviting testers.

The seven specs divide the reviewed full-product requirements by delivery milestone. They retain
the complete news, intelligence, research, saved-work, design, learning/tutor and operating scope.
Migration/current-visual parity is the first milestone; it is not the invited-alpha release.

## Ordered reading and delivery

| Order | Specification | Required result before its exit | Context carried forward |
|---|---|---|---|
| 01 | [Preserve and migrate](01-preserve-and-migrate.md) | Recoverable reference, current behavior/data/UI on the selected stack, verified identity/schema/job transition and safe cutover. | Refreshed parity/schema/route inventory, exact evidence/vector/file ownership, known discrepancies and recovery evidence. |
| 05 | [The new look, Threads and Follow](05-editorial-reader-experience.md) (runs second, decided 2026-12-29) | One look for everybody on phone and laptop, a landing page with current news, Stories connected into Threads, and Follow. | The look and its measured rules, the visitor test, Threads and their measured quality. |
| 02 | [News evidence and bounded storage](02-news-evidence-and-storage.md) | Real usable independent input meets the predeclared source rubric; source revisions and measured storage changes preserve required meaning. | Selected source facts, provenance/version/date contracts, diagnostic results, actual resource/cost observations and retained evidence rules. |
| 03 | [Developing Story intelligence](03-developing-story-intelligence.md) | Visitor-independent checked shared updates, meaningful milestones, focused Entity exploration and supported dated connections. | Evaluated support/publication contract, refresh timing/invalidation, stable Story/Entity meaning and correction cases. |
| 04 | [Private research and saving](04-private-research-and-saving.md) | Supported scoped cross-Story answers and owned saved Briefs/notes with frozen evidence and deliberate refresh. | Retrieval/support evaluation, multi-Story owned-result contract, privacy and correction behavior. |
| 06 | [Learning and tutor](06-learning-and-tutor.md) | Chosen study/test/review/progress and adaptable text tutoring, with preserved attempt meaning, controls and optional character/reminders. | Learning/support/scoring contracts, actual task/delivery costs and correction/control evidence. |
| 07 | [Release and operation](07-release-and-operation.md) | All agreed journeys, admission/privacy, source/support/cost/resource and real recovery checks pass before five invitations. | Operating/recovery instructions, measured release evidence and the plan for the first post-invitation learning review. |

Use the prerequisites in each spec, not just its number. Visual exploration can start after 01
when useful, but finished interfaces depend on the relevant data contracts. Authentication,
admission, ownership, secrets and safe paid work apply whenever those functions are exposed;
they do not wait for spec 07. A failing stage gate is recorded and resolved before dependent
work advances. No parallel build is required by this organization.

## Shared contract

- Use [CONTEXT.md](../../../CONTEXT.md) vocabulary and the accepted ADRs. Start with
  [ADR-0038](../../adr/0038-student-first-product-and-free-alpha.md) and its later extension,
  [ADR-0041](../../adr/0041-product-targets-and-student-intelligence.md). Later explicit user
  decisions govern supersession; old course constraints alone do not dictate product choices.
- Preserve current Student, Investor and Admin behavior/data during migration. Further Investor
  development is deferred. The release audience is general-current-affairs Students, with useful
  anonymous shared reading and five invited Indian adults in the free alpha.
- Every displayed factual claim needs valid frozen evidence and evaluated support. Keep exact
  historical evidence bytes/hashes, local UUID ownership and vector-space meaning. A matching
  vector dimension, valid citation ID or source count alone is not sufficient evidence of quality.
- Live news/research uses eligible real accepted Story evidence, not synthetic Curated Corpus
  reporting or a raw-firehose shortcut. Preserve fixture/demo parity, closed fixture clustering
  and the labeled mixed legacy graph exception. Co-mention is distinct from a typed relationship.
- Keep canonical Article identity, source revision/provenance/date meaning, remembered Entity
  review decisions, and saved Brief/attempt meaning. Corrections, new world events and disputes
  have different effects. Cleanup cannot silently erase required citations or owned history.
- Evaluate perspective/known ownership concentration separately from origin independence and
  factual support; unknown placement remains unknown. Comparisons name their evaluated material
  and limits. Partial or unseen source text cannot establish an Article-wide omission, and an
  attributed Publisher rating remains separate from a Story finding.
- Keep Clerk identity separate from local roles/ownership/admission; no MFA requirement is added.
  Verify private access before retrieval/provider work and keep private questions/notes out of
  shared caches and ordinary logs. A valid login alone does not admit an uninvited person.
- Reuse shared checked output for ordinary public reads. One scheduling owner and domain handlers,
  bounded/reserved paid work and reconciliation of unknown provider outcomes protect operation.
  Automatic refresh and support checking need explicit actual-workload costing.
- Follow the look of ADR-0046, which replaced the Expressive editorial direction. Research,
  learning and explanation are chosen; the optional tutor character does not burden reading.
  Reuse suitable existing UI parts and purposeful motion without adding unrelated products.
- Both private operating scenarios cover the same product and cohort. No scenario establishes
  source supply, model quality, capacity, invoices or a launch date. Verify those at the named
  stage; do not silently increase spending or remove agreed journeys to manufacture a pass.

## Context beyond the specifications

These documents are the active chronological work contracts. They do not replace the underlying
research, dated facts, decision receipts or the reviewed 70-story master. In the founder's local
workspace, the single private context entry point is
`.scratch/tessera-launch/specs-context-guide.md`. It names the minimum supporting reading for
each stage, records superseded choices, and points to the retained research/history inventory.
The private master is `full-product-spec.md` in that same directory; preserve its reviewed
version rather than editing it to match a shorter summary.

Public project specifications belong in this directory. Personal operating limits, availability,
account context, raw conversation and private research stay outside publishable docs. Those
local annexes are not guaranteed to exist in a clean clone. If they are unavailable, obtain the
needed context before selecting paid settings; never invent private limits or turn a dated
quote into current billing permission. No personal numeric budget or scheduling detail is
published by these specs.

Read the index and shared contract, the current stage spec, then its relevant ADRs and named
supporting notes. Do not read all historical documents or the whole conversation on each task.
Use the research register/chronology to resolve an actual question or a named currentness check.
Older maps, breakdowns and comparisons remain reference/history rather than competing active plans.

### Retained public research

The first research round is consolidated in the [tracked research archive](../../archive/README.md),
with all original commits retained in default-branch ancestry. The links below pin the original
evidence to its recorded revision and remain valid after merged branch names are removed.
These are dated research, not current source permission, model pricing or feasibility proof.

| Subject | Preserved research |
|---|---|
| Student value and business hypotheses | [October 19 research](https://github.com/kohilsharma/tessera/blob/2ef3d17e8cfee112a051356d2d238b1bc066afcc/docs/research/2026-10-19-student-news-business.md) |
| Ingestion and source-quality measurement | [October 19 research](https://github.com/kohilsharma/tessera/blob/089f30a2dd59a1a783d991795808ae3616e19c67/docs/research/2026-10-19-student-news-ingestion.md) |
| Content and bias-rating use | [October 19 research](https://github.com/kohilsharma/tessera/blob/ee699dfc04434d6d206dfe223ea5730ad4741600/docs/research/2026-10-19-student-news-content-rights.md) |
| News evidence access | [October 19 research](https://github.com/kohilsharma/tessera/blob/fc9fd44b7ec9a644d9041d91283aaf2144fead34/docs/research/2026-10-19-story-evidence-access.md) |
| Original Story analysis and its basis | [October 19 research](https://github.com/kohilsharma/tessera/blob/c1da0234fbe47a98bee971a0bed8a9e43e83a74f/docs/research/2026-10-19-story-analysis-basis.md) |

## Progress and review

Before a stage is executed, a later authorized ticketing step can divide that spec into complete
observable slices with genuine blockers. No ticket graph is created by the split itself.
Record actual decisions and stage-exit evidence in the existing project state narrative, linking
the relevant spec and retaining measured parameters needed by the next stage. Do not discard
unsolved source/quality/owner decisions merely to clear a dependency.

Record observed founder review/debug/verification effort at the first parity slice, reforecast
at the exits of 01 and 02, and pass those observations forward against the private availability
constraint. Do not wait until release to learn whether the forecast needs adjustment.

The master received GPT-6 Astra High review and correction verification. The chronological set
and its context coverage require their own Astra High review; that outcome is recorded in the
private review record. A completed documentation review is separate from owner acceptance,
implemented behavior, empirical release gates and approval to deploy or invite users.
