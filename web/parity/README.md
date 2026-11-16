# Visual parity check

Stage 01 ports the app with no visual change. This check puts the reference and the new app side by side
and fails when a ported route differs.

- Reference: Vite on 5173, proxying to Express on 4000.
- New: `next start` on 3000, rewriting `/api/v1/*` to FastAPI on 8000.
- Each backend runs on its own clone of one restored template, with Mock providers, so the two data sets
  are the same and neither touches the reference database `tessera`.

```bash
docker compose up -d                       # Postgres 5433, Redis 6380
web/parity/run.sh                          # clones, starts all four servers, runs, drops the clones
# or reuse clones (kept afterwards):
PARITY_CLONE_A=tessera_visual_a PARITY_CLONE_B=tessera_visual_b web/parity/run.sh
cd web && npm run parity -- -g landing     # just the checks, servers already up
```

Prerequisites: a template from `scripts/restore-verify.sh template SNAP` (`PARITY_TEMPLATE`, default the
newest `tessera_ref_*`), `npm install` in `backend/`, `frontend/` and `web/`, `uv sync` in `server/`, and a
browser for Playwright: `npx playwright install chromium`, or `PARITY_CHROME=/usr/bin/google-chrome`. The
script refuses to start if ports 3000, 4000, 5173 or 8000 are busy.

## What it compares

`visual.spec.ts` takes a full-page screenshot of each route on both apps at 560, 1050 and 1440 px, for each
palette the route shows, with locale `en-GB`, timezone UTC, reduced motion, scale factor 1 and the OS colour
scheme set to the palette's mode. Signed-in cases also set the selected user's stored `colorMode` on
both disposable clones. It checks `data-theme` and the `dark` class on both sides, then
compares the images with `pixelmatch` (anti-aliasing tolerant). A route fails when the page heights differ or
more than `PARITY_MAX_DIFF_RATIO` (default 0.05 %) of the pixels differ. Per-test numbers go to
`output/<stem>.json`. On failure `output/<stem>.reference.png`, `.next.png` and `.diff.png` are kept.
`output/` is gitignored.

Both contexts load the declared font faces on `/status` before opening the tested route. Clerk sign-in
already warms Next's fonts, whereas JWT setup does not warm Vite's; a cold native select can retain a
different text baseline after fonts load even when its final computed style and box are equal. The
preparation makes font-loading conditions equal without changing page styles or the pixel threshold.

Live values (a timestamp) are painted over in both shots with the route's `mask` selectors. Nothing else is
masked.

The `story-analysis*` cases compare the whole read-only Analysis panel, including its heading,
provenance and populated/empty/error states, for all roles and widths. The reference's named Request
analysis, Save analysis and Make flashcards commands are removed from these screenshots only; S01-15,
S01-17 and S01-18 own them. An Admin's Lens selector stays. Both panels are placed at the page origin
in a screenshot-only fixture, at their original measured widths, above the sticky header. Their
internal layout and content are unchanged. This avoids different rasterisation caused by the
unported sections above them, without cropping, padding or changing the pixel threshold. Size
checks still apply. Empty/error reads are stubbed identically on both apps; populated reads
use the cloned databases. D44 adds frozen-excerpt popovers only in `web/`, so their opening is checked
by interaction tests rather than compared against a reference which has no excerpt view.

`computed-styles.spec.ts` is the Tailwind check: it needs only the built Next app. It shows the page's
computed styles are unchanged by Tailwind's layers and that Tailwind's preflight would change them (which is
why `tailwind.css` leaves preflight out).

## Adding a route (page tickets)

1. Port the page, with its CSS as it is.
2. Add an entry to `ROUTES` in `routes.ts`: `name`, `path` (the same path on both apps), `palettes` (each
   `[theme, mode]` the route shows to the audience that reaches it), a `ready` selector that appears once
   data has loaded, and `mask` selectors for any live value.
3. A route behind a login sets `session` to `student`, `investor` or `admin` in `routes.ts`. The
   reference gets a JWT signed with the run's `JWT_SECRET`; the new app gets a real Clerk session from the
   development instance: `sessions.ts` creates a throwaway Clerk user (key from `web/.env.local`, never a
    `sk_live_` key), links it to the same first active user of that role on clone B, signs in with a one-time ticket, and
   deletes the user afterwards. `run.sh` adopts clone B and runs the Alembic revisions first, and starts
   FastAPI with the real Clerk keys from `server/.env` and `CLERK_AUTHORIZED_PARTIES=http://localhost:3000`.
4. A route that needs an Investor-owned Brief sets `investorBrief: true`. `sessions.ts` inserts one fixed row
   (`INVESTOR_BRIEF_ID`) on both clones and removes it after the case only on a clone where this run inserted it (the insert fails if the id
   already exists). `brief-full*` routes are captured with the viewport resized to the full page height, after
   fonts load, and the spec asserts every `main` rectangle and the page size equal the 900px layout before
   comparing. No crop, mask or tolerance is added.
5. Run `web/parity/run.sh`, read the diff images of any failure, fix the page (or, if the difference cannot be
   avoided, record it in `docs/verification/stage-01/discrepancies.md` with the screenshots), and set the
   route's row in `docs/verification/stage-01/parity-map.md` to `parity verified` with the run's output as
   evidence.

Do not raise `PARITY_MAX_DIFF_RATIO` to make a route pass.
