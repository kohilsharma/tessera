> Historical course plan, retained as implementation evidence. Its old workflow and
> authority instructions do not govern new work. Use the [current specifications](../../../specs/startup-rework/README.md)
> and accepted ADRs for the product rework.

# 01 — Shell

Navigation, accounts, deletion, the shared pagination control, and the seed teardown.

This chapter is first because everything in it is used by every page after it. The
pagination control in particular is built once here and then consumed by chapters 04,
05, 06 and 07, which is why those chapters say "use the shared control" rather than
each specifying one.

Depends on: nothing.
Reserved migration timestamp: `1755775000000`.

---

## 1. Make the navbar role-aware

- [x] Nav links branch on the signed-in role, and Timeline is dropped as a destination.

`frontend/src/components/AppShell.tsx` holds a flat `NAV_LINKS` const with six entries
(Stories, Search, Timeline, Graph, My Briefs, Flashcards) and no role branching
anywhere in the file. An investor currently sees Flashcards and My Briefs.

Replace it with a function of role:

| Role | Links |
|---|---|
| Student | Stories, Articles, Search, Graph, My Briefs, Flashcards |
| Investor | Stories, Articles, Search, Graph, My Briefs, Watchlist |
| Admin | Stories, Articles, Search, Graph, Admin |
| Signed out | Stories, Search |

Articles is the new `/articles` route from chapter 04. Build the nav entry now and let
it 404 until that chapter lands, or gate it behind a constant you flip there. Watchlist
points at the investor dashboard's watchlist section until chapter 06 gives it a route.

Timeline leaves the navbar. It stays reachable from the search page, which is where
chapter 05 puts the interactive one. Do not delete the `/timeline` route; only the nav
entry goes.

Six items is the practical ceiling for this bar. If a role needs a seventh, something
else has to go.

**Check:** a frontend test that renders `AppShell` once per role and asserts the exact
link set, including that an investor sees no Flashcards link.

---

## 2. Put Dashboard in the identity menu

- [x] The profile panel offers Dashboard, Account and Sign out.

`frontend/src/components/IdentityMenu.tsx` currently renders exactly two items, a link
to `/account` and a sign-out button. The only route to a dashboard anywhere in the
chrome is the wordmark in `AppShell.tsx`, which is not discoverable.

Add a Dashboard link pointing at `/dashboard` as the first item. Leave the wordmark
pointing there as well; a logo going home is conventional and costs nothing.

**Check:** extend the identity-menu test to assert all three items.

---

## 3. Let a user edit their own account

- [x] Email and password are changeable from `/account`.

`PATCH /auth/me` in `backend/src/routes/auth.ts` accepts `colorMode` and rejects
everything else with a 422. There is no path to change an email or a password, which is
the "no edit account details" complaint.

Note that `User` in `backend/src/entities/User.ts` has no display-name column at all,
only `email`, `passwordHash`, `role`, `colorMode`, `active`, `createdAt`. Adding a
display name is optional and not required by anything; if you want it, add it in the
same migration as item 5 rather than a separate one.

Extend `PATCH /auth/me` to accept, all optional:

- `email` — validated, lowercased, checked for uniqueness, returning 409 on collision
  rather than letting the unique constraint throw a 500.
- `currentPassword` and `newPassword` — a password change requires the current one and
  verifies it with the same bcrypt comparison the login route uses. Reject a
  `newPassword` sent without a matching `currentPassword`.
- `colorMode` — unchanged.

Keep the existing refusal of `role` and `theme`. The reasoning in the comment above
that handler still holds: a silent drop leaves the caller believing it took.

Changing an email does not invalidate the existing JWT, because the token carries
`sub` and `role` and neither changes. Changing a password should not either, since
there is no refresh-token rotation in this build. Do not add session invalidation here.

Rebuild `frontend/src/pages/Account.tsx` around three separate forms rather than one:
email, password, appearance. One combined form means a failed password confirmation
also loses a typed email.

**Check:** backend tests for the collision 409, the wrong-current-password 401, and
that a `role` in the body is still refused.

---

## 4. Guard the last active admin

- [x] Nobody can deactivate or delete the last active admin, including themselves.

This is the bug that locked the install out. `PATCH /admin/users/:id` in
`backend/src/routes/auth.ts` validates field types and nothing else. There is no
self-guard and no last-admin guard, so an admin can set `active: false` on their own
row and the install has no way back in through the application.

Write one predicate and use it from every path that could remove admin access:

```
wouldStrandTheInstall(targetUserId, nextState) -> boolean
```

It returns true when the target is currently an active admin, the next state is either
inactive or deleted or a non-admin role, and no other active admin exists. Refuse with
a 409 and a message that says why, not a generic validation error.

Three call sites must use it: the admin role change, the admin deactivate, and the
account deletion in item 5. Putting the check in one function is the point. A guard
written into the deactivate handler alone leaves the demote-to-student path and the
delete path both able to strand the install.

**Check:** a backend test that seeds exactly one active admin and asserts all three
paths refuse. Then a second test with two admins asserting all three succeed.

---

## 5. Account deletion

- [x] A user can delete their own account, an admin can delete any account, everything
      owned goes with it, and it is confirmed by typing the email.

There is no delete endpoint anywhere today, and `AdminUsers.tsx` states "there is no
delete action" as policy. That policy is reversed.

**The foreign keys do not currently allow this.** Check before you write the endpoint:

- `Flashcard.owner` already has `onDelete: "CASCADE"`.
- `IntelligenceBrief.owner` is a plain `@ManyToOne` with no `onDelete`, so it defaults
  to NO ACTION and a delete will fail on the constraint.
- `WatchlistItem.owner` is the same.
- `flashcard_reviews` and `FlashcardCitation` cascade from the flashcard, so they are
  covered once the flashcard row goes, but verify rather than assume.

So the migration at `1755775000000` drops and recreates the `ownerId` foreign keys on
`intelligence_briefs` and `watchlist_items` with `ON DELETE CASCADE`. Update the entity
decorators in the same commit so a fresh `synchronize` and the migration agree.

Then two endpoints:

- `DELETE /auth/me` — requires the caller's current password in the body. Runs the
  item 4 guard.
- `DELETE /admin/users/:id` — admin only. Runs the item 4 guard. Does not require the
  target's password, obviously, but does require the admin be deleting somebody who is
  not themselves via this route; self-deletion goes through `DELETE /auth/me` so the
  password check is not bypassable.

On the frontend, both flows use one shared confirmation dialog that requires typing the
account's email address exactly before the destructive button enables. Build it on
`@base-ui-components/react`, which is already a dependency. Do not use `window.confirm`.

Uploaded cover images on deleted briefs are left on disk. There is no cleanup pass for
them and writing one is out of scope; note it in the repo-state entry so it is a known
gap rather than a surprise.

**Check:** a backend test that creates a user with a brief, a flashcard and a watchlist
item, deletes the user, and asserts all four rows are gone and the delete did not throw
on a constraint.

---

## 6. Confirm destructive admin actions

- [x] Role change and deactivate ask once before firing.

`frontend/src/pages/AdminUsers.tsx` fires `update.mutate({ role })` directly from the
select's `onChange`, so a mis-click changes somebody's role with no confirmation, and
deactivate is a single unguarded click.

Use the same base-ui dialog as item 5, in a lighter form: a plain confirm for role
change and deactivate, the typed-email form only for delete. Three different weights of
destruction should not all feel identical, but none of them should be a bare click.

The role select must not visually change until the mutation succeeds, otherwise a
cancelled confirm leaves the dropdown showing a role the user does not have.

**Check:** a frontend test that cancels the dialog and asserts no mutation fired and the
select still shows the original role.

---

## 7. One pagination control, page size 20

- [x] Every list over 20 items paginates, using one shared component.

The backend already has `DEFAULT_PAGE_SIZE = 10` and `MAX_PAGE_SIZE = 50` in
`backend/src/lib/listQuery.ts`, and `/stories`, `/search`, `/briefs`, `/study`,
`/admin/users` and the admin registers already paginate through `EntryRegister` and
`goToPage`.

Two changes:

1. Change `DEFAULT_PAGE_SIZE` to 20. Leave `MAX_PAGE_SIZE` at 50.
2. Extract the paging control that `EntryRegister` currently owns into a standalone
   component in `frontend/src/components/listControls.tsx`, exporting previous, next,
   a page indicator, and the total. It must be usable by a list that is not an
   `EntryRegister`, because the lists that need it in chapters 05 and 07 are not.

Lists that are currently unpaginated and must consume it. Each is repeated in its own
chapter, listed here so the shared component is built against the full set of callers:

| List | File | Chapter |
|---|---|---|
| Graph "Names in the graph" | `Graph.tsx` | 05 |
| Neighbourhood "Reported alongside" | `EntityNeighbourhood.tsx` | 05 |
| Search timeline lanes and rows | `SearchTimeline.tsx` | 05 |
| Admin publishers (4,540 rows) | `AdminDashboard.tsx` | 07 |
| Story merge picker (a bare `<select>`) | `adminRegisters.tsx` | 07 |
| Prompt templates | `dashboard.ts` route | 07 |

Do not paginate the story timeline marks. That list is bounded by the bucket cap and
chapter 05 replaces the whole component.

**Check:** the existing pagination tests still pass at the new page size, and one test
of the extracted control on its own.

---

## 8. Make `npm run seed` exit

- [x] The seed process terminates when it finishes.

`main()` in `backend/src/seed.ts` does call `AppDataSource.destroy()`, so Postgres is
not what is holding the process open. The culprit is Redis: `seedAll()` ends with
`invalidateComparableStoriesCache()`, which goes through `backend/src/lib/cache.ts`,
and that module lazily constructs a client and never closes it. An open ioredis
connection keeps the event loop alive indefinitely.

Export a `closeCache()` from `lib/cache.ts` that quits the client if one was ever
constructed and is a no-op otherwise, then call it from `main()` after `seedAll()` and
before `AppDataSource.destroy()`.

Do not fix this with `process.exit(0)`. That would also mask a genuinely unflushed
write later, and the same leak affects any other short-lived script that touches the
cache.

While you are in there, check whether `backend/src/worker.ts` has the same problem on
shutdown. It is long-lived so it does not show the symptom, but a missing quit on
SIGTERM is the same bug.

**Check:** `time npm run seed` returns to the prompt. If you want it asserted, a test
that calls `closeCache()` twice and does not throw covers the no-op path.

---

## Done when

- The navbar shows a different set of links per role and no investor sees Flashcards.
- Dashboard is reachable from the identity menu.
- A user can change their own email and password from `/account`.
- Deactivating or deleting the last active admin is refused from all three paths.
- Deleting a user removes their briefs, flashcards and watchlist rows without a
  constraint error.
- Role change and deactivate both confirm.
- Page size is 20 and the paging control is importable on its own.
- `npm run seed` exits.
- Both backend and frontend suites pass, and `npm run build` succeeds in `frontend/`.
- The narrative is appended to `docs/repo-state/`.
