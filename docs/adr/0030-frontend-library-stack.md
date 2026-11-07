# 30. Frontend library stack: headless behaviour, our own CSS

Date: 2026-09-03, rewritten 2026-09-08 (chapter 05 item 6, to name where each library lives)
Status: Superseded by ADR-0042 for the target stack (`web/`). Still describes the reference
`frontend/` until stage 01 retires it (S01-28). The Base UI, Recharts, Cytoscape, Motion and Phosphor
picks carry over; the rejection of Tailwind and shadcn does not.
Depends on: ADR-0022 (build order), the Phase 3.6 spec (`docs/phase-3.6-spec.md`), `DESIGN.md`

## Context

Phase 3.6 rebuilds the frontend around three role themes over one token contract. The previous
build had **five runtime dependencies total** and hand-rolled everything: CSS bar charts driven by
an inline `--share` custom property, zero icons, one keyframe, and a 968-line global stylesheet of
which a third was unreachable. That asceticism is the thing being corrected.

The course fixes only Express, PostgreSQL, TypeORM, React and JWT. Everything above that is open,
and this is a course project rather than a business, so libraries are chosen on fit and access
rather than on licensing for commercial resale.

Picking these once, here, matters more than the individual picks: a component library chosen
per-ticket produces three vocabularies in one app.

The 2026-09-08 rewrite adds a **where it lives** line to every pick. When a dependency is declared
and nothing imports it, or a section claims a library no route reaches for, this ADR drifts from
the repo — and "the libraries section states where each library is used, and it is true" was the
close-out condition of chapter 02 item 7. Three declared-but-never-imported packages were removed
in the same pass (`@tanstack/react-table`, `@tanstack/react-virtual`, `cytoscape-popper`); the
picks below stand, and each returns as a dependency the moment a surface needs it.

## Decision

### Component behaviour — **Base UI** (`@base-ui-components/react`)

Unstyled primitives: dialog, popover, select, tabs, tooltip, menu, switch, and the focus/keyboard/
ARIA behaviour underneath them.

Base UI reached a stable v1.0 in 2026, is built by the people behind Radix, Floating UI and
Material UI, and is the more actively maintained primitive layer now that Radix's updates slowed
after the WorkOS acquisition. shadcn/ui has defaulted to it since July 2026.

**Where it lives:** `Button`, `Input` and `Select` in `components/primitives.tsx`, the confirm
dialog in `components/confirmDialog.tsx`, and the Admin console's controls in
`pages/AdminDashboard.tsx`. Deliberately not everywhere: a native `<input type="date">` or a plain
`<button>` is the platform's own answer, and Base UI is for the behaviours the platform does not
carry.

Rejected: **Radix** (same shape, slowing); **React Aria** (hooks-first and more verbose than we need
— worth revisiting only if we hit a pattern Base UI lacks, such as a date picker); **MUI, Chakra,
Ant Design** (styled libraries would fight a six-palette token system all the way down).

### Styling — **CSS Modules** over the token contract

Vite supports CSS Modules with no added dependency and no build-step change. Co-locating a
component's styles with the component is the direct fix for a 968-line global sheet.

**Where it lives:** `primitives.module.css`, `marketPanel.module.css`, `StoryDetail.module.css` and
`Landing.module.css`, beside the components that wear them — plus `styles.css`, which remains the
global sheet for the archetypes and the token aliases, because a rule every register shares is
rightly global. The Bureau-era token names (`--bureau-ink` and friends) live there as aliases into
the contract, not as a second palette.

Rejected: **Tailwind**. It would add a class vocabulary and a migration for no capability we lack —
our theming is already CSS custom properties, which is what Tailwind v4 itself themes with. Its
strongest pull is shadcn/ui, whose value is *styled* copy-paste components that we would restyle for
three themes on arrival. Rejected: **styled-components / emotion**, for runtime cost we have no
reason to pay.

### Charts — **Recharts**

Composable React components, SVG, straightforward to drive from CSS custom properties, which is what
lets one chart wear three themes. Our datasets are small by construction — 50 graph names, 60
timeline buckets, five sectors, one price series — so SVG-node-per-point, Recharts' real limitation,
never binds.

**Where it lives:** the coverage spectrum's stacked bar (`components/primitives.tsx`), the market
panel's price line (`components/marketPanel.tsx`), and the one timeline component both timeline
views draw (`components/timelineRegister.tsx`, chapter 05 item 1 — which is what retired the last
hand-rolled bar rows).

**The one deliberate exception:** a *meter* is not a chart. A register row's measure and a
dashboard's measure bar are one filled span stating one value (`--share` in `styles.css` and
`primitives.module.css`), with the number that states it printed beside them. Recharts has no
meter, and wrapping one number in a `ResponsiveContainer` would spend a ResizeObserver and an SVG
per row to say what one span already says. The exception is examined and written down here rather
than left as an unexamined hand-rolled bar under a sentence claiming none exist; the moment a meter
needs a second series, it is a chart and moves to Recharts with this paragraph deleted.

Rejected: **ECharts** (~1MB, earns it above ~100k points, which we will never have); **Chart.js**
(canvas and imperative, harder to theme per role); **visx** (~15KB and maximum control, but it costs
developer time we would rather spend on the product — reach for it only if a bespoke mark is needed
that Recharts genuinely cannot draw).

### Graph — **keep Cytoscape**, add `cytoscape-fcose`

Cytoscape is already installed and already rendering the graph. It is the richest all-in-one
toolkit and correct for midsize graphs, which at a 50-name view cap is exactly what we have. The
complaint about the graph is configuration — `autoungrabify`, `autounselectify`, `animate: false`,
no hover, no tooltip — not the renderer.

**Where it lives:** one drawing for both graph surfaces, `components/graphRegister.tsx` — the
bounded global view and one Entity's neighbourhood, plus the community grouping and the name
search's canvas highlight (chapter 05 items 3 and 4). fcose is the layout, registered once at
module level, because it is the one that understands compound parent nodes. Cytoscape 3.33.1 ships
no `markovClustering`, so the communities are label propagation in plain JS over the edge list.
`cytoscape-popper` was removed unused: the tooltip is one positioned `div`, and popper would have
re-implemented it.

Rejected: **sigma.js** and **react-force-graph** (WebGL, earning their keep from roughly 5,000
nodes upward). Rejected again, for the record: **Neo4j** (ADR-0019) — a graph database changes
nothing about rendering.

### Motion — **Motion** (`motion`), used via `LazyMotion` + `m`

Best-in-class for enter/exit and layout transitions, which is precisely the sign-in transition and
list reordering. The `LazyMotion` + `m` pattern ships ~4.6KB initially and loads features on demand,
so the cost is proportionate.

**Where it lives:** the six-motion vocabulary itself (`components/motion.ts`, DESIGN.md §7), the
route transitions in `components/AppShell.tsx`, the neighbourhood's evidence drawer, and the search
timeline's lanes. Pages reach for the vocabulary by name; nothing invents a seventh motion —
including the canvas, whose settle is the `enter` duration run by the layout rather than by Motion.

Rejected: **GSAP** (~23KB core; its strengths are scroll-driven and timeline-heavy work we do not
do); **react-spring** (physics we do not need); **plain CSS alone** (enough for the sign-in sweep by
itself, but not for list enter/exit and shared-layout transitions).

### Icons — **Phosphor** (`@phosphor-icons/react`)

Already the design canvas's own choice. Regular / bold / duotone weights map cleanly onto the three
themes' different densities.

**Where it lives:** the shell and its identity menu, the graph's viewport controls, the role panels'
heading marks, the record command buttons — every drawn icon in the app.

### Tables and long lists — the shared register, paged; TanStack when a table arrives

The admin registers are ruled registers that sort server-side and page through the shared
`Pagination` control (`components/listControls.tsx`); the reader indexes do the same through
`useListQueryParams`. No surface yet needs client-side column sorting or virtualisation, so
**TanStack Table and TanStack Virtual are not installed** — they remain the pick for the surface
that does, and the install is one command away. Virtualisation stays deliberately *not* the default
answer to unbounded lists: scroll containers and pagination handle almost all of them, and a list
measured to be slow is the one that gets virtualised.

### Backend — almost nothing new

- **Redis cache**: `ioredis` is already installed (BullMQ uses it). No new dependency.
- **Market data**: `undici` is already installed. No vendor SDK. (Named Finnhub here; the provider
  is Tiingo — ADR-0036. The point stands either way: no SDK, just `fetch`.)
- **Structured logging**: add `pino` + `pino-http`.
- **Rate limiting**: add `express-rate-limit`, with `rate-limit-redis` so the limit is shared across
  processes rather than per-instance.

## Consequences

- One vocabulary across the app: behaviour from Base UI, marks from Recharts, motion from Motion.
  A ticket that reaches for something else needs a reason on the issue.
- Themes stay cheap. Every library chosen here is unstyled or CSS-variable-driven, so adding a
  seventh palette would be a token block, not a component fork.
- Bundle stays modest: Base UI is tree-shaken per primitive, Motion is lazy-loaded, Recharts is the
  one substantial add.
- The backend grows by two small dependencies, both closing gaps named in spec §22.1.
- If Base UI turns out to lack a pattern (a date picker is the likely one), React Aria is the
  documented escape hatch for that component alone — not a second general vocabulary.
- Every **where it lives** line above is checkable with `grep`; when one goes stale, this ADR goes
  stale with it, and the fix is to correct both in the same change.
