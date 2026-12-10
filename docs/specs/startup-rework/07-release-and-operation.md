# 07. Release and operation

Master story IDs covered/reused: 47-56, 61-70, and final release checks for 1-6.

Prerequisites: stages 01-06 are complete and their evidence remains valid for the selected release candidate. Admission enforcement for signed-in and costly actions was completed before those surfaces were exposed; stage 07 re-verifies it. All agreed journeys, source/support gates, actual cost, privacy handling, recovery and rollback are checked before invitations. The private operating annex is required locally to supply the actual selected cap and founder-effort boundary.

Deliverable and exit gate: one reviewable release record links the selected build, source/support decisions, representative journey checks, invitation gate, actual whole-product cost, operator procedure, recovery and rollback evidence, and the initial observation/review plan. Only after all release-critical checks pass may the operator invite five selected India-based adults aged 18 or older to a free alpha. This specification does not execute a deployment or send invitations.

Handoff after 07: once the initial observation period ends, review actual task completion, feedback and operating records, then decide the next improvement or cohort from that evidence. The post-observation review is not a pre-invitation condition.

**Amended for now by ADR-0044 and ADR-0045 (2026-12-10).** Hosting is one AWS instance running the app in containers, with restic backups to S3 and a second store outside AWS, in place of the OVH Singapore VPS and OVH Object Storage below. Models are open weights chosen by measurement, free hosts first, in place of OpenRouter billing. Where they differ, those ADRs govern. Their invite-only Preview is not the alpha: a Preview invitation does not meet this spec's invitation gate.

## Problem Statement

Migration parity and successful feature implementation do not establish release readiness. The alpha depends on eligible reporting, supported published claims, private ownership, predictable paid work, invitation-only admission, a usable operator routine and a recovery path that can restore the actual product. A quote, a configured backup, a successful happy-path login or a passing citation-ID check alone cannot prove these outcomes.

The first cohort is deliberately small, but that does not prove source coverage, reduce shared acquisition cost proportionally, or establish capacity for a large public audience. The initial release needs useful anonymous news, complete private journeys for admitted adults, safe limits and a clear way to learn from real use. Founder effort and ongoing review are part of the operating model and must be recorded against the private operating boundary, not replaced with an invented public number.

## Solution

Treat readiness as evidence across the complete product. Verify every agreed reader, research, saved-work, study, tutor and necessary Admin journey using representative real content. The real evidence collection must meet its declared India/world, topic, independence, freshness and usable-text rubric. Synthetic fixtures, metadata-only rows and the retained firehose graph cannot inflate real-news or RAG coverage. Every tested factual output must pass semantic support checks over the frozen passage actually shown to the model, including qualifications, dates, negation and copied corroboration. Citation validity is necessary but not sufficient.

Operate the accepted planning topology as one application on one selected OVH Singapore VPS: web/API and worker responsibilities, PostgreSQL and Redis on the host, Celery for background work, and one Beat scheduler. PostgreSQL run history remains authoritative when workers are stopped. Admin and scheduled work share handlers and one execution path. Configure the selected Clerk identity provider while keeping local Tessera UUID, active status, role and ownership authoritative. No MFA requirement is added. Use OpenRouter for consolidated application AI billing where suitable; record actual provider/model identity and cost. These are targets to verify, not proof of eligible provider terms, sufficient capacity or a complete bill.

Reserve budget for fixed services and shared news before custom tasks. Include acquisition, model calls, embeddings, routine validation, research/tutor use, storage, backups, domain/mail and applicable currency/tax/payment charges. Protect the shared-news budget from custom work. Bound tasks, reserve cost, reconcile actual charges and hold unknown outcomes for reconciliation rather than blindly repeating them. If a workload exceeds the selected privately agreed scenario, pause or bring back the real cost/access decision; do not silently raise the cap or remove an accepted journey.

Back up recoverable database and files to encrypted off-host OVH Object Storage with usable keys and instructions held outside the VPS. Treat the included VPS backup as an additional layer. A laptop copy is optional and must not be assumed online continuously. Rehearse restoration to a separate host, measure the roughly one-hour lost-work and 24-hour recovery targets, and record what those results do and do not prove. Reconcile restored local identities with Clerk state, including disabled and deleted users. Rehearse application rollback after writes have occurred and preserve or forward-repair post-switch writes; an old image alone cannot reverse incompatible data changes.

Before inviting anyone, set an initial observation period, a review date and an existing-channel feedback method. After observation, review consented feedback and current records. No new analytics, feedback widget, market interview program or paid observability product is required.

## User Stories

1. As a reader, I want useful anonymous news and search, so that the public product has value without account creation.
2. As a Student, I want signed-in actions available only to an admitted active local identity, so that provider authentication alone cannot expose private or costly functions.
3. As an Admin, I want invited, uninvited verified and disabled formerly invited accounts handled correctly, so that invitation and revocation are real controls.
4. As a Student, I want my actual AI data handling explained before use, so that I can make an informed choice about submitting questions and study work.
5. As an Admin, I want local UUIDs, roles and ownership to survive identity-provider changes and restoration, so that external IDs never take over Tessera records.
6. As an Admin, I want a controlled deletion and restore procedure, so that backup recovery does not silently reactivate removed users or lose the intended deletion state.
7. As an Admin, I want one scheduler and common manual/scheduled handlers, so that work is not duplicated by competing processes.
8. As an Admin, I want durable PostgreSQL job histories readable with a worker stopped, so that I can inspect work during a failure.
9. As an operator, I want paid work bounded, reserved and reconciled, so that retries and unknown outcomes do not multiply charges.
10. As a reader, I want healthy shared news and saved work to remain available when custom work reaches its limit, so that one task cannot consume the whole product budget.
11. As an Admin, I want real source coverage and support quality checked before release, so that a small cohort does not receive synthetic or unsupported news as fact.
12. As an Admin, I want a measured restore with evidence, files, ownership and keys, so that recovery claims match a demonstrated procedure.
13. As an Admin, I want rollback to preserve writes made after cutover, so that returning to a previous release does not discard user work.
14. As an Admin, I want a bounded operating routine for freshness, failures, spend, storage, backup and support, so that the alpha can be maintained without a separate operations organization.
15. As an Admin, I want actual workload, cost and founder review effort recorded, so that later scope decisions use observed conditions.
16. As an invited adult Student, I want the alpha to be free, so that I can use the agreed research and learning journeys without checkout.
17. As an operator, I want an initial observation plan and later review, so that invitations begin with a question we can answer and the result follows actual use.

## Implementation Decisions

### Pre-invitation release gates

Complete and link an evidence checklist for each agreed journey, using the specified public source/support contracts. Include current and historical research, conflicts, source correction, a missing-history refusal, saved evidence, edited card and prior attempt meaning, optional tutoring controls, Admin review and ordinary anonymous access. Check phone/laptop and relevant empty/error/limit states. Do not claim that a refusal passes coverage; record answerable coverage separately.

Reconfirm that live news/research excludes synthetic Curated Corpus content and firehose graph evidence. The current two-Article/two-distinct-Publisher Story floor remains; independence is evaluated beyond Publisher IDs. Include the source rubric result, same-URL/same-mode correction behavior, change-driven shared publication after the old hourly boundary, declared clock for the conditional roughly 30-minute freshness target, and a measured costed refresh frequency. Review doubtful outputs and routine automatic publication under the evaluated support method. Preserve dated last-good output where a checked refresh fails.

Admission is enforced before signed-in exposure, not merely before invitation email. A verified but uninvited identity and a disabled previous invite must fail access to private and costly actions. Local UUID and role checks precede retrieval, storage and provider calls. Anonymous shared reading remains available. Test another user's saved work, disabled access, sign-in recovery and account switching. Tell invited users the actual AI/provider handling; do not claim no-training or source permission without a verified basis. Controlled Admin deletion and Clerk/local reconciliation are sufficient for this cohort; no self-service privacy portal is required.

Use both privately agreed operating scenarios as the planning cases for the same feature and quality floor. Verify the selected private cap against actual quotes, taxes/fees and measured workload. The cap values and personal operating limits belong in a private annex, not this public-safe tracked document. No scenario is a subscription tier or a guarantee that any source/model workload fits. Protected shared work comes before per-user custom allowances. Derive those allowances only after costs are measured. No 1,000-user same-cost or capacity promise is made.

### Hosting, recovery and operation

Keep the deployment proportionate: one VPS, separate API/worker responsibilities, PostgreSQL, Redis, Celery and one Beat owner. Avoid a second service stack, permanent paid staging host, custom billing platform or paid observability service absent demonstrated need. Build/version releases outside production, keep the previous release, health-check the active one, and control database compatibility. PostgreSQL run history is durable; scheduled and Admin triggers use the same handler. Verify that queued work, retries and spend reservations survive restart or reconcile safely.

Select and rehearse one encrypted off-host backup mechanism for database and files. Preserve encryption keys/instructions outside the failure domain. Check backup consistency across database and uploaded files, frozen EvidenceSets, saved Briefs, notes, attempts, UUID ownership, account status and queued work. Measure the actual restore point and elapsed time on a separate host. The approximately one-hour RPO and 24-hour RTO are targets, not promises until measured; record misses and the recovery procedure needed to improve them. The provider's included backup and optional laptop copy are additional layers, not substitutes for the tested off-host path.

Rehearse rollback after at least one post-switch write. A previous release can be restored only if new data remains readable or is forward-repaired; do not discard the new write by restoring an old database as if no user activity occurred. Document which release/schema states are compatible and the action that preserves new records. Restore must reconcile Clerk identities with local status/role and must not reactivate a disabled or deleted account merely because an older backup contained it.

Use a modest routine around existing Admin histories, provider usage and backup status: inspect failed work and freshness, spend and unknown outcomes, disk/storage headroom, recovery lag, doubtful output and user support. Bound logs and restrict credentials, database/Redis access and Admin rights. Set a practical cadence, alert destination and safe pause behavior during authorized operations planning; do not invent a 24/7 on-call promise. Pause affected paid or publication work for a serious evidence error while keeping unaffected reading useful.

Before invitations, record the initial observation length, review date and existing feedback channel. After the observation period, use consented feedback and current operational records to review completed reading/research/study tasks, voluntary return, evidence usefulness, failure/limit friction, actual service cost and founder effort. Decide whether to continue, change scope or invite another cohort from those findings. Do not require results from this future period before the first invitations.

## Testing Decisions

Recheck the chosen-action return journey across sign-in: an admitted active user resumes the relevant private task, uninvited/disabled identities stay denied, and no provider/save completion is claimed before authorization. Confirm early M1/M2 effort records and reforecasts were carried forward, rather than first measuring them at release.

Use a single release checklist with pass/fail/open status and links to evidence. Run the connected user journeys on representative real content, not only the synthetic fixture set. Include supported answer and refusal cases, source disagreement/copying/correction, missing-history questions, timeline dates, focused Entity paths, private research/save/reopen/refresh, card edit after attempt, guided tutor adaptation/override/skip/pause/exit, and ordinary anonymous news.

Verify invited, uninvited verified and disabled previously invited identities before any signed-in exposure. Test local role/owner checks before provider calls, account recovery, deletion procedure and restored Clerk/local reconciliation. Confirm no private note/query crosses owners or enters ordinary logs/shared caches. Inspect actual user disclosure and source/provider use statements for accuracy.

Run a five-reader concurrency check on the selected host for the agreed journeys and background work; measure responsiveness and resource headroom. This is a cohort-fit check, not a general load or scale guarantee. Fill the whole-product cost worksheet using current selected services, source behavior, actual route token/model use, retries, storage, backup, mail and applicable charges. Include both private scenarios and the same quality floor.

Perform an actual encrypted off-host restore to a separate host, including database and files, and record observed data loss window and elapsed recovery time against the targets. Verify evidence bytes, notes, attempts, ownership, disabled/deleted status and run history. Rehearse cutover and rollback after writes, proving those writes survive or are explicitly forward-repaired. Restart/stop workers and inspect durable history. Test paid-task interruption, unknown outcome, exhausted allowance and shared-news protection.

The final checklist must show the observation period/review date/channel is planned before invitations. A completed alpha review is a follow-up after observation, based on actual feedback and records. Reuse earlier test evidence only when it still represents the release candidate; identify changes that make it stale.

## Out of Scope

No deployment, invitation sending, provider purchase, vendor outreach, paid observability stack, custom billing or incident platform, MFA, self-service privacy portal, 24/7 operations promise, public uptime SLA, or same-cost 1,000-user guarantee. No exact archive completeness or source coverage claim beyond measured evidence. No post-invitation outcomes are required before initial invitations.

## Further Notes

Public decisions: [ADR-0038](../../adr/0038-student-first-product-and-free-alpha.md), [ADR-0039](../../adr/0039-saved-research-and-date-aware-history.md), [ADR-0040](../../adr/0040-thirteen-plus-and-cost-first-ai-providers.md), [ADR-0041](../../adr/0041-product-targets-and-student-intelligence.md), [ADR-0005](../../adr/0005-vite-react-spa-node-backend.md), and [ADR-0033](../../adr/0033-provider-terms-access-and-cost.md). ADR-0041 selects the planning destinations; they still require eligibility, cost and recovery evidence. ADR-0033 does not establish a no-training contract.

Local context required, unavailable in a clean clone: `full-product-spec.md` (reviewed master; do not edit), `astra-spec-review-2026-10-25.md` (final correction verification), `build-plan.md`, `readiness.md`, `operations.md`, `vps-cost-recovery-plan.md`, `alpha-cost-envelope-2026-10-25.md`, `fixed-cost-recheck-2026-10-25.md`, `specs-context-guide.md` (relevant private stage/cost context), `research-register.md`, `decision-chronology.md`, and `reader-journey.md`. The private operating annex is required locally for the actual founder cap and effort limits. Named private notes are planning lineage only and are unavailable in a clean clone; no private budget amount, schedule, identity or account detail is reproduced here.

This specification describes readiness evidence to collect. It does not claim that sources, output quality, costs, five-reader fit, invitation controls, restore or rollback have been verified.

**Carried from stage 01 ([#180](https://github.com/kohilsharma/tessera/issues/180)).** Discrepancy rows left open at the stage 01 exit review (2026-11-17) for this spec's grilling. Full row text: `docs/verification/stage-01/discrepancies.md` (local, gitignored).

- **D37, last-admin lock.** `lib/last_admin_guard.py` counts active Admins with no lock and its callers write after it, so two Admins demoting each other at once can strand the install (`tessera provision-admin` recovers it). Founder decision at stage exit (2026-11-17): no lock while there is one Admin. Add `SELECT ... FOR UPDATE` on the Admin rows once a second Admin exists.
- **D61, one API worker.** Generation's in-flight dedupe map lives in the process (`shortcut:` in `generation/run.py`), so the API runs one uvicorn worker. Use a Postgres advisory lock or Redis before running more.
- **D73, large uploads.** A multipart body over 10 MiB is refused up front only when `Content-Length` declares it; a chunked body is spooled whole before the size check. Use a streaming parser if large bodies matter.
- **D26, Clerk password sentinel.** Clerk-only users store `!clerk` in the NOT NULL `users.passwordHash`. Revisit the column after a production Clerk import.
- **D94, unexplained edge count.** Graph pass 1 built 336,944 edges on the reference and 336,958 on the port. A uuid tie-break in the edge bound's order is the likely cause, not proven; pass 2, over identical Entity ids, matched on every edge.
- **Fixture accounts.** The three live accounts are the course fixtures renamed to `<role>-s0107+clerk_test@example.com`, and the course seed password is documented. That spelling matches neither `FIXTURE_DOMAIN` nor `FIXTURE_EMAILS` (`auth/accounts.py`). Delete, deactivate or guard them before any production Clerk import.
- **Dynamic signed-in pages.** The root layout calls Clerk `auth()` on every request and reads `/auth/me` when signed in, so every document renders dynamically, signed in or not (PR #176).
