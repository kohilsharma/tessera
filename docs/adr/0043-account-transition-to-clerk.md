# 43. Account transition to Clerk: map by clerkUserId, import bcrypt, never link by email

Date: 2026-11-09
Status: Accepted
Amended 2026-12-24 (PV-25, #218, PR #261): Selection also skips `+clerk_test@example.com` accounts. The live demo accounts are
spelled `<role>-s0107+clerk_test@example.com`, and a dry run against the production instance offered to import them.
Depends on: ADR-0013 (JWT and RBAC; the reference keeps it, the target uses Clerk sessions), ADR-0004 (role isolation),
ADR-0041 (product targets), spec 01 "Identity"

## Context

The course build signs people in with its own bcrypt hashes and a JWT. The target (ADR-0041) signs in
through Clerk. The restored data holds local users who own Briefs, Flashcards, reviews and watchlist items
by `users.id`. After the move each must sign in as the same local row, and no step may link or elevate the
wrong person. The course app never verified an email, so an address in `users` proves nothing about who
holds it.

## Decision

**The mapping is `users."clerkUserId"`** (nullable, unique). `users.id` stays the owner key of every
foreign key. Each Clerk user carries `external_id` = the local UUID, which is a cross-check and the way an
interrupted import resumes, never the authority.

**Import (`tessera import-users`) creates Clerk users from local rows** with the local email, the existing
bcrypt digest (`password_hasher: bcrypt`, so people keep their password) and `external_id`. The email is
created `reserved`: unverified, usable for sign-in, not claimable by anyone else. The returned Clerk id is
stored in `clerkUserId` row by row, so the command is idempotent and resumable. If a crash lands between
the Clerk create and the local write, the next run finds the Clerk user by `external_id`, checks that its
email is the local one and stores the id (`resumed`).

**Email never links.** A Clerk user that already has a local user's email is reported (`duplicate-email`)
for a manual decision. Two local emails that differ only by case are reported (`duplicate-case`), not
merged. An `external_id` held by a Clerk user with a different email is reported (`external-id-taken`).

**Local authority over role and active state.** Clerk holds no role (public and private metadata stay
empty) and a token claim never grants one. A local `active = false` stays refused by the API whether or not
the user has a Clerk account. Neither command ever changes a role, reactivates a user or points a mapping
at a different local UUID.

**Selection.** Course fixture accounts (`*@tessera.local` and `*+clerk_test@example.com`) are skipped unless `--include-fixtures`, and that
flag is refused on an `sk_live_` key. Inactive users are skipped unless `--include-inactive`. A key starting
`sk_live_` is refused unless `--allow-live-keys`. A row without a bcrypt digest (a user who registered
through Clerk, holding the `!clerk` sentinel) is skipped: Clerk already owns that credential. The command
reads Clerk's users once, then makes one create call per user, behind an 80-calls-per-10-seconds throttle
(Clerk's development limit is 100). A rejected create (one address Clerk refuses) is recorded and the run
continues; any other Clerk failure, such as an outage or a 429, stops the run, and re-running resumes.

**Reconciliation (`tessera reconcile-identities`) reports; `--apply` fixes two safe cases.**

| Drift | Reported as | `--apply` |
|---|---|---|
| local `clerkUserId` not in Clerk | `dangling-mapping` | clears it, so the account can be re-imported (only when Clerk lists at least one user; zero users looks like the wrong instance) |
| Clerk `external_id` with no local user | `orphan-external-id` | nothing |
| Clerk `external_id` of a local user mapped elsewhere or unmapped | `mapping-mismatch` | nothing (`import-users` resumes the unmapped case) |
| row in `clerk_pending_deletions` | `pending-deletion` | retries the Clerk delete; a missing Clerk user counts as done |
| pending deletion for a Clerk id a local user maps to | `pending-deletion-in-use` | nothing, never deletes |

Exit status is 1 while drift remains.

## Consequences

- A restored older snapshot has no mappings for users imported later: reconciliation reports them as
  mismatches and `import-users` re-attaches them by `external_id` (fixtures need `--include-fixtures`). Disabled users stay disabled; only
  `users."clerkUserId"` changes (rehearsal: `docs/verification/stage-01/identity.md`).
- Clerk refuses `.local` addresses, so the course fixture accounts cannot be imported as they are
  (`@tessera.local`). The default exclusion is therefore the normal case.
- A user whose password lives only in Clerk (`!clerk`) is resumed by `import-users` while their Clerk user exists
  (no digest is needed). If the Clerk user is gone, nothing can be re-imported: there is no digest to carry. They sign up
  again or an Admin resolves the account by hand. This is why
  `--apply` refuses to clear mappings when Clerk lists no users at all. After a rollback to Express
  (S01-26) these users cannot sign in by password until they reset it.
- No legacy-JWT bridge is kept (the cutover needs none): `web/` and `server/` accept Clerk sessions only.
