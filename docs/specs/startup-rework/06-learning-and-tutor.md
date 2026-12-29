# 06. Learning and tutor

Master story IDs covered/reused: 35-46.

Prerequisites: stage 01 preserves existing Flashcards, attempts and notes; stages 02-03 establish eligible source revisions, dated evidence, correction dependencies and the evaluated claim-support method; stage 04 provides owned saved answers with frozen evidence; stage 05 provides a usable reader path into chosen study. Before signed-in learning or other costly actions are exposed, invitation-only admission and active local identity/role checks must already be enforced. This gate precedes release stage 07.

Deliverable and exit gate: a Student can choose cited Flashcards, short self-tests, spaced review, or optional text tutoring; retain honest attempt meaning across later edits and corrections; control optional goals, streaks and reminders; and complete the ordinary flow without being pushed into a lesson. The invited alpha remains free.

Handoff to 07: tested learning and tutor journeys, actual task and reminder delivery costs, correction behavior, ownership/admission proof and resource needs ready for a whole-product release check.

## Problem Statement

News learning is optional support for readers who want it. It should help with recall, comprehension and evidence judgment without turning current affairs into an exam product, a locked path or a mandatory diagnostic. A supported answer can change after an Article correction, and a Student can edit a card for personal use. Keeping old citations attached to edited text preserves provenance, but it does not prove the new wording. Likewise, keeping a row for an earlier attempt is not enough if later edits make it look as though the Student answered a different question.

Tutoring must adapt to relevant study results while leaving the learner in control. It must not require an enduring learner profile, constant inference or a model call for each keystroke. A short optional guided flow needs a clear skip, pause and exit path. Ordinary reading remains light and independent of tutor assets.

## Solution

Let Students choose self-study, a short test, review, or a text tutor. Learning items use frozen cited evidence and dates. Mix recall with comprehension and evidence judgment, but distinguish those outcomes. A disputed account is a comparison exercise, not an arbitrary objectively graded answer. Feedback names the relevant evidence and limitation; it does not treat a valid citation as proof that the answer is supported.

Flashcards remain editable and their provenance remains visible. Mark whether wording is Tessera-supported or user-authored/edited; an edit does not inherit the original answer's support assessment. Retain enough immutable context for each new scored attempt to explain the question, answer, evidence version and assessment used at the time. Existing legacy history that lacks those details remains identified as incomplete; do not invent content that was never recorded. Keep the representation and support/scoring mechanics for M6 implementation design, without prescribing a table layout.

Offer direct text questions or short stepwise guided tutoring. Starting interests and depth are optional and skippable. Guided practice may adapt to relevant study results, while the learner can override difficulty. There is no compulsory diagnostic, permanent profile, or blocked exit. Use a mix of choices and occasional short written practice with cited feedback. A branded animated or 3D character may appear only in a tutor session the learner chooses. No voice mode or paid checkout is part of the alpha.

## User Stories

1. As a Student, I want editable cited Flashcards, so that I can put supported material into a form useful to me.
2. As a Student, I want an edit to remain distinguishable from Tessera's supported wording, so that preserved citations are not mistaken for verification of my changes.
3. As a Student, I want short tests on supported dated facts and evidence judgment, so that practice covers understanding as well as recall.
4. As a Student, I want spaced review and private progress, so that I can revisit material without public comparison.
5. As a Student, I want disputed reporting treated as a comparison, so that a quiz does not reward one unsupported position.
6. As a Student, I want a new scored attempt to retain the item, answer, evidence version and assessment meaning from that attempt, so that a later edit cannot rewrite my learning history.
7. As a Student, I want older attempt records described honestly where they lack content history, so that the product does not fabricate what I answered.
8. As a Student, I want correction context on affected cards and attempts while preserving notes and prior work, so that I can understand what changed.
9. As a Student, I want optional goals, streaks and controllable learning reminders, so that any return support follows my choices.
10. As a Student, I want a reminder choice separate from sign-in email, so that product notifications do not appear to be an automatic part of authentication.
11. As a Student, I want direct tutor questions or a short guided text session, so that I can choose the kind of help I need.
12. As a Student, I want optional interests and starting depth that I can skip, so that tutoring can begin without a mandatory profile or diagnostic.
13. As a Student, I want guided practice to adapt to relevant study results while letting me override difficulty, so that the session is responsive without taking control away.
14. As a Student, I want mixed choice and occasional short written practice with cited feedback, so that tutoring can address both recall and explanation.
15. As a Student, I want pause and exit controls at every guided step, so that I can leave without finishing a sequence.
16. As a reader, I want the optional branded character confined to chosen tutor sessions, so that ordinary news reading stays quick and focused.
17. As a Student, I want reading and research to work without starting a lesson, so that learning remains my choice.

## Implementation Decisions

### Evidence, edits and attempts

Every product-authored factual answer key and feedback claim must follow the same frozen-evidence citation and semantic support rules as research. Include the evidence date and any source or answer limitation that changes the question's meaning. A question about a changing policy must be graded for the date it names, not against today's answer. When sources are unresolved, ask the Student to compare evidence or explain the uncertainty; do not mark one account as objective truth.

Editing a card preserves the original provenance and evidence links as context, but it does not copy forward a "supported" status to the new wording. A personal edit is still allowed; it may be useful as a private note or prompt. Before edited wording is treated as a supported answer key, generated feedback basis or tutor assessment, apply the M6-selected support/scoring rule. Do not call a new provider for every keystroke; validation can occur at an intentional save, practice or assessment boundary chosen during implementation.

New scored attempts must preserve enough immutable meaning to recover what the Student saw and how it was assessed: the question/answer content or stable version, evidence version, date context and relevant assessment result. M6 chooses the smallest representation that provides this behavior. Historical attempts whose old persistence omitted question/answer content remain readable as legacy records with that gap disclosed; do not backfill imaginary text. Preserve personal notes and earlier attempt context when a correction flags affected study material.

Correction handling distinguishes: a later development that does not invalidate a dated item; a source correction that weakens or reverses support and requires affected current practice to be reviewed; and ongoing dispute that should remain a comparison. Retain old attempts and frozen evidence. Offer a corrected or refreshed study version rather than silently changing what was attempted. A known-wrong item must not continue as an unchanged supported answer key in new scored practice; choose the modest review/hold behavior in M6 without building a general event platform.

### Tutor behavior and control

Direct tutor use accepts a question and answers from eligible retained evidence. Guided use proceeds in short, comprehensible steps and can include an explanation, a question, a hint and cited feedback. Starting interests and depth are optional in-session choices, not a required account profile. A guided session can adapt to relevant study results where available, but must explain or make clear the chosen difficulty and permit an override. The Student may skip a step, pause, exit or continue later without losing previously saved work. No diagnostic is required to start.

Assessment combines multiple-choice with occasional short written responses. Feedback should point to supporting evidence, identify an unsupported or incomplete response, and distinguish recall from comprehension/evidence judgment. Do not invent a universal learner model, tutoring framework or fixed model quality threshold. Tutor text and any character assets load only after the Student chooses the tutor; ordinary reading does not wait for or download those assets.

Goals, streaks and learning reminders are optional, private and controllable. A Student can turn reminders off and see whether they are active. Choose a modest delivery mechanism and include its actual delivery cost and failure behavior in the selected private operating annex. Clerk authentication email supports sign-in/recovery only; it is not assumed to deliver product reminders. Do not introduce an analytics or notification mini-product.

Keep all alpha learning free. Bound and reserve paid tutor/study work against actual measured task cost, protect shared news capacity, and reconcile uncertain provider outcomes before retrying. No voice interface, paid checkout, subscription tier or entitlement system is introduced.

## Testing Decisions

Edit a supported card, preserve its source links, and confirm the edited wording is no longer presented as having inherited the original support status. Make a new scored attempt, then edit the card and verify the old attempt still identifies its original question, answer/evidence version and assessment meaning. Inspect a legacy attempt that lacks those fields and confirm the interface does not manufacture them.

Exercise recall, comprehension, evidence comparison, dated facts and disputed reporting. Include a supporting passage with a qualification, a source correction, a later development and a copied report. Verify corrected material is flagged or held from new scored use according to the selected M6 rule while prior attempts and notes remain intact. Confirm an old answer remains valid for its historical date when only a later development occurred.

Run a guided session with optional interests/depth skipped, relevant prior study results present, adaptive difficulty, learner override, choice and written practice, and cited feedback. Verify that no diagnostic is compulsory and that skip, pause and exit paths work, and that a direct question can be asked independently. Confirm tutoring does not load its character or other heavy assets during ordinary reading.

Enable/disable goals, streaks and reminders, test delivery status and failure, and verify reminder spend is accounted separately from Clerk authentication mail. Use multiple users to check private progress and notes are owner-scoped. Exercise cost reservation, limits, provider failure and unknown-result reconciliation while healthy shared news remains usable. Check invited, authenticated-but-uninvited and disabled users before exposing signed-in learning.

## Out of Scope

No exam-preparation product, compulsory lesson, diagnostic, permanent learner profile, voice tutor, paid checkout, user subscription, global news preferences, per-keystroke model call, prescribed SQL table design, public progress leaderboard, or automated objective grading of disputed facts. The optional character is not part of normal reading.

## Further Notes

Public decisions: [ADR-0034](../../adr/0034-flashcards-own-frozen-evidence.md), [ADR-0027](../../adr/0027-generation-partial-acceptance-no-escalation-ladder.md), [ADR-0039](../../adr/0039-saved-research-and-date-aware-history.md), [ADR-0040](../../adr/0040-thirteen-plus-and-cost-first-ai-providers.md), and [ADR-0041](../../adr/0041-product-targets-and-student-intelligence.md). ADR-0040's historical 13+ scope is superseded for this alpha; the invited alpha is India-only and 18+.

Local context required, unavailable in a clean clone: `full-product-spec.md` (reviewed master; do not edit), `astra-spec-review-2026-10-25.md` (final correction verification), `current-plan.md`, `reader-journey.md`, `learning-delivery-proposal.md`, `operations.md`, `readiness.md`, `specs-context-guide.md` (relevant private stage/cost context), `research-register.md`, and `decision-chronology.md`. The private operating annex is required locally for the actual budget and founder-time constraints. Research on retrieval practice and spaced review supports trying these behaviors, but does not establish that engagement mechanics improve current-affairs understanding or validate Tessera's outcomes.

This spec incorporates the final Astra corrections: edited wording does not inherit support; new attempt meaning is preserved; missing legacy history remains honest; tutor starting choices are optional; adaptation can use relevant study results with a learner override; and goals/reminders have control checks. These are required observable behaviors, not a selected storage or model design.

**Changed by stage 05 (2026-12-29, [#273](https://github.com/kohilsharma/tessera/issues/273)).** Stage 05 explains five hard
words inside Stories; this stage adds more and may ask them back later. Reminders here also cover followed Stories:
stage 05 shows what is new on the desk and sends nothing.
