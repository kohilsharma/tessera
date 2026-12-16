# 42. Frontend stack for the target: Next.js, Tailwind and shadcn available, existing CSS kept during parity

Date: 2026-11-07
Status: Accepted
Supersedes: ADR-0030 (frontend library stack) for the target stack in `web/`. ADR-0030 keeps
describing the reference `frontend/` until stage 01 retires it (S01-28).
Depends on: ADR-0031 (theme by role), ADR-0041 (product targets), `DESIGN.md`

## Context

ADR-0030 chose Vite, CSS Modules and Base UI for the course build, and rejected Tailwind and
shadcn/ui. Its reasons were sound for that build: theming was already CSS custom properties, and
shadcn's value is styled copy-paste components that would have been restyled for three themes.

ADR-0041 then selected Next.js, React and TypeScript with Tailwind and shadcn reuse as the product
target, and stage 01 (epic #119) ports the current app onto it with no visual change. Spec 05
(Expressive editorial) is the redesign, and it comes later. So two things are true at once: the
target stack includes the tools ADR-0030 rejected, and for the whole of stage 01 the screens must
look exactly as they do now.

## Decision

**Framework: Next.js App Router**, TypeScript, React 19.3 (amended below; 19.2 matched the reference), exact
pinned versions, in `web/`. Same-origin `/api/v1/*` is rewritten to FastAPI (`API_ORIGIN`, default
`http://localhost:8000`), so the fetch layer keeps the relative URLs the reference uses. Routes
live in two groups: public (the signed-out `Masthead`) and authenticated (a placeholder for S01-06).
One client provider owns the `QueryClient`, created once per browser tab and per request on the
server.

**Styling during parity: the existing CSS, unchanged.** `tokens.css` and `styles.css` are imported
as global CSS and the CSS Modules files are kept as they are. `DESIGN.md` remains the token
contract; `tokens.test.ts` still holds the stylesheet to its section 3 hex for hex. Until
`frontend/` is retired a test also keeps the two copies of the stylesheets byte-identical.

**Tailwind v4 is installed for later stages, with preflight off.** Its theme (`@theme inline` in
`web/src/styles/tailwind.css`) maps colour utilities onto the existing custom properties, so a
utility such as `bg-paper` is correct under all six palettes and no second set of values exists.
`@import "tailwindcss"` includes preflight, which resets headings, lists, buttons and borders; the
ported pages rely on browser defaults in places, and `parity/computed-styles.spec.ts` measures that
preflight changes their computed styles. Tailwind's default theme is left out too: it puts
`--default-transition-*` custom properties on every element. Only the utilities layer is imported,
with our own theme. Then the shipped page's computed styles equal the page with every Tailwind rule
deleted. That check compares the Next page with and without Tailwind, not against the reference
(the reference has no Tailwind, and the visual parity run covers that pair). Only colours are mapped
so far; spacing, type-size and radius utilities get theme values from the `--s-*` and `--t-*`
scales when a stage first uses them. The
ticket that first restyles a page with Tailwind decides whether to turn preflight on, and
re-measures.

**shadcn/ui is available, and nothing is restyled with it in stage 01.** Components that the
redesign wants can be copied in then, mapped onto the tokens above.

**Kept from ADR-0030, unchanged:** Base UI for headless behaviour, Recharts for charts, Cytoscape
with fcose for the graph, Motion for the six named motions (`DESIGN.md` section 7), Phosphor for
icons, and TanStack Query for server state. Each is added to `web/` by the first page that imports
it. The "where it lives" lines in ADR-0030 stay accurate for `frontend/`; `web/` states its own
when the page that uses a library lands. TanStack Table and Virtual remain uninstalled.

**First paint.** The reference applies the stored role and mode palette in `main.tsx` before React
mounts. Next sends HTML first, so the root layout carries a small inline script, generated from
`theme.ts`'s own tables, that sets `data-theme` and the `dark` class (and `theme-color`) before the
first paint. A test runs it against `applyTheme()` for every role, mode and OS setting.

**Visual parity is checked, not asserted.** `web/parity/` screenshots each ported route on the
reference (Vite 5173 on Express 4000) and on the new app (Next 3000 on FastAPI 8000), each on its
own clone of one restored template, at 560, 1050 and 1440 px for each palette the route shows, and
fails above a small pixel threshold, keeping the diff images. Page tickets add their routes to it.

## Consequences

- Both stacks carry the same visual contract for stage 01: `DESIGN.md`, `tokens.css`, `styles.css`.
- A page ticket does not choose a styling approach. It ports the page's CSS as it is, adds its
  route to the parity check, and leaves Tailwind for stage 05.
- Tailwind adds no runtime cost to a page that uses none of its utilities, since only used
  utilities are emitted.
- Components move over with the first page that needs them. Three things were carried whole
  because the ticket names them as shared seams: `uiStates.tsx` (the four states), `theme.ts`
  (role and mode behaviour) and the fetch plumbing in `api/client.ts`. `RefusedState`, the motion
  vocabulary and the Base UI primitives were not.
- When `frontend/` is retired, ADR-0030 becomes purely historical and the byte-identity test goes.

## Amendment: React 19.3 (2026-12-16, #237)

React 19.2 was chosen to match the reference build. The reference was retired in S01-28 (#147),
so nothing ties `web/` to that version any more. The founder approved React 19.3 with the grouped
dependency update in #237. Exact pinned versions and the no-visual-change rule before spec 05
still hold; the public pages of #237 were screenshot-compared against `main` at 1440 px, and only
the status page's check time differed.
