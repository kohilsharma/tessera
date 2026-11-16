import { INVESTOR_BRIEF_ID } from "./sessions";

// The routes the visual parity check covers. A page ticket adds one entry per route it
// ports (README.md, "Adding a route").
//
// `palettes` are the palettes the route can show to the audience that reaches it, as
// [theme, mode]. Signed-out routes wear Newsroom, light or dark by the OS setting.
export type Theme = "newsroom" | "terminal" | "studio";
export type Mode = "light" | "dark";

export type ParityRoute = {
  /** Test title and screenshot file stem. */
  name: string;
  /** Same path on both apps. */
  path: string;
  palettes: ReadonlyArray<readonly [Theme, Mode]>;
  /** CSS selectors whose content is live data (a timestamp). Painted over in both shots. */
  mask?: string[];
  /** Resolves when the page has finished loading its data. */
  ready: string;
  /**
   * Compare only this element instead of the full page. For a route whose reference page still carries
   * sections that a later ticket ports (the Story record's Analysis and Timeline), so the full-page
   * heights differ by design until then.
   */
  region?: string;
  /**
   * Move `region` to the page origin before the shot (visual.spec.ts, `isolateRegion`). For a region below content the
   * two apps draw differently by design, whose fractional offset would otherwise shift its text by a sub-pixel.
   */
  isolate?: boolean;
  /** Exercise the Analysis read's empty/error states on both stacks, without generating anything. */
  analysisState?: "empty" | "error";
  /**
   * Fail when the new app logs a console error or throws on load (a hydration mismatch is one). For a route that
   * loads browser-only code, where "builds" and "renders" are different claims. Failed requests are not counted:
   * Next prefetches routes a later ticket ports.
   */
  cleanConsole?: boolean;
  /** Signed-in routes: the role whose session both apps are given (the first such user on each clone). */
  session?: "student" | "investor" | "admin";
  /** A temporary Investor-owned Brief on both clones, removed after this case. */
  investorBrief?: boolean;
};

export const WIDTHS = [560, 1050, 1440] as const;

export const ROUTES: ParityRoute[] = [
  {
    name: "landing",
    path: "/",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: "main h1",
  },
  {
    name: "status",
    path: "/status",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    // "Checked at" is the server's clock, so it differs between any two runs.
    mask: ["main dl time"],
    ready: "main h1",
  },
  {
    name: "login",
    path: "/login",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: "main h1",
  },
  {
    name: "register",
    path: "/register",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: "main h1",
  },
  {
    name: "account",
    path: "/account",
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".stated-page .record-note",
    session: "student",
  },
  {
    name: "account-investor",
    path: "/account",
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".stated-page .record-note",
    session: "investor",
  },
  {
    name: "account-admin",
    path: "/account",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".stated-page .record-note",
    session: "admin",
  },
  {
    name: "admin-users",
    path: "/admin/users",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".entry",
    session: "admin",
  },
  {
    name: "admin-user",
    path: "/admin/users/{user:student}",
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".record-mast h1",
    session: "admin",
  },
  {
    name: "stories",
    path: '/stories',
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".entry",
    session: "student",
  },
  {
    name: "stories-investor",
    path: '/stories',
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".entry",
    session: "investor",
  },
  {
    name: "stories-admin",
    path: '/stories',
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".entry",
    session: "admin",
  },
  {
    name: "articles",
    path: '/articles',
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".entry",
    session: "student",
  },
  {
    name: "articles-investor",
    path: '/articles',
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".entry",
    session: "investor",
  },
  {
    name: "articles-admin",
    path: '/articles',
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".entry",
    session: "admin",
  },
  {
    name: "article",
    path: `/articles/{sql:SELECT id FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' AND "analysisTextMode" = 'api_content' ORDER BY "publishedAt" DESC, id LIMIT 1}`,
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".record-mast h1",
    session: "student",
  },
  {
    name: "article-investor",
    path: `/articles/{sql:SELECT id FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' AND "analysisTextMode" = 'api_content' ORDER BY "publishedAt" DESC, id LIMIT 1}`,
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".record-mast h1",
    session: "investor",
  },
  {
    name: "article-admin",
    path: `/articles/{sql:SELECT id FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' AND "analysisTextMode" = 'api_content' ORDER BY "publishedAt" DESC, id LIMIT 1}`,
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".record-mast h1",
    session: "admin",
  },
  // The graph canvas is masked: fcose starts from random positions, so two draws of the same graph (even on the same
  // app) differ. Everything around it (the corpus ledger, the legend, the rail's register, the masthead) is compared.
  // The plot's own size is not masked away: the mask paints over its box in both shots, so a box that differs shows.
  {
    name: "graph",
    path: "/graph",
    palettes: [["studio", "light"], ["studio", "dark"]],
    mask: [".graph-plot"],
    ready: ".graph-plot canvas",
    cleanConsole: true,
    session: "student",
  },
  // "United States", the most co-cited Entity of the review152 template (97,860 edge rows): a full neighbourhood.
  {
    name: "graph-entity",
    path: "/graph/entities/ace789b5-2f07-4cef-8183-9c52e31d8b34",
    palettes: [["studio", "light"], ["studio", "dark"]],
    mask: [".graph-plot"],
    ready: ".graph-plot canvas",
    cleanConsole: true,
    session: "student",
  },
  {
    name: "story-mast",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".record-mast h1",
    region: ".record-mast",
    session: "student",
  },
  {
    name: "story-mast-investor",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".record-mast h1",
    region: ".record-mast",
    session: "investor",
  },
  {
    name: "story-mast-admin",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".record-mast h1",
    region: ".record-mast",
    session: "admin",
  },
  {
    name: "story-coverage",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".record-mast h1",
    region: "#coverage",
    session: "student",
  },
  {
    name: "story-coverage-investor",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".record-mast h1",
    region: "#coverage",
    session: "investor",
  },
  {
    name: "story-coverage-admin",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".record-mast h1",
    region: "#coverage",
    session: "admin",
  },
  {
    name: "story-rail",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: ".record-mast h1",
    region: ".rail-aside",
    session: "student",
  },
  {
    name: "story-rail-investor",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: ".record-mast h1",
    region: ".rail-aside",
    session: "investor",
  },
  {
    name: "story-rail-admin",
    path: `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: ".record-mast h1",
    region: ".rail-aside",
    session: "admin",
  },
  // The whole read-only Analysis panel (S01-10); visual.spec.ts removes only the named later-ticket commands.
  {
    name: "story-analysis",
    path: `/stories/{sql:SELECT g."storyId" FROM generation_runs g WHERE g.status = 'completed' AND g.lens = 'student_context' AND EXISTS (SELECT 1 FROM articles a WHERE a."storyId" = g."storyId" AND a."storyAssignmentStatus" = 'auto_accepted') ORDER BY (SELECT count(*) FROM analysis_claims c WHERE c."generationRunId" = g.id) DESC, g.id LIMIT 1}`,
    palettes: [["studio", "light"], ["studio", "dark"]],
    ready: 'section.record-section:has(> h2:text-is("Analysis")) dl.record-note',
    region: 'section.record-section:has(> h2:text-is("Analysis"))',
    session: "student",
  },
  {
    name: "story-analysis-investor",
    path: `/stories/{sql:SELECT g."storyId" FROM generation_runs g WHERE g.status = 'completed' AND g.lens = 'investor_implication' AND EXISTS (SELECT 1 FROM articles a WHERE a."storyId" = g."storyId" AND a."storyAssignmentStatus" = 'auto_accepted') ORDER BY (SELECT count(*) FROM analysis_claims c WHERE c."generationRunId" = g.id) DESC, g.id LIMIT 1}`,
    palettes: [["terminal", "light"], ["terminal", "dark"]],
    ready: 'section.record-section:has(> h2:text-is("Analysis")) dl.record-note',
    region: 'section.record-section:has(> h2:text-is("Analysis"))',
    session: "investor",
  },
  {
    name: "story-analysis-admin",
    path: `/stories/{sql:SELECT g."storyId" FROM generation_runs g WHERE g.status = 'completed' AND g.lens = 'student_context' AND EXISTS (SELECT 1 FROM articles a WHERE a."storyId" = g."storyId" AND a."storyAssignmentStatus" = 'auto_accepted') ORDER BY (SELECT count(*) FROM analysis_claims c WHERE c."generationRunId" = g.id) DESC, g.id LIMIT 1}`,
    palettes: [["newsroom", "light"], ["newsroom", "dark"]],
    ready: 'section.record-section:has(> h2:text-is("Analysis")) dl.record-note',
    region: 'section.record-section:has(> h2:text-is("Analysis"))',
    session: "admin",
  },
];

for (const route of ROUTES.filter((route) => route.name.startsWith("story-analysis"))) {
  for (const analysisState of ["empty", "error"] as const) {
    ROUTES.push({
      ...route,
      name: `${route.name}-${analysisState}`,
      analysisState,
      ready: `${route.region} ${analysisState === "empty" ? ".record-prose" : ".state-error"}`,
    });
  }
}

// S01-11: search, the search timeline and the Story timeline, once per role palette.
const STORY_WITH_MOST_MEMBERS = `/stories/{sql:SELECT "storyId" FROM articles WHERE "storyAssignmentStatus" = 'auto_accepted' GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`;
const STORY_WITH_TICKER = `/stories/{sql:SELECT a."storyId" FROM gkg_annotations g JOIN articles a ON a.id = g."articleId" JOIN entities e ON e.kind = 'organization' AND e."normalizedName" = btrim(regexp_replace(lower(g."surfaceName"), '[^[:alnum:]]+', ' ', 'g')) AND e.ticker IS NOT NULL WHERE a."storyAssignmentStatus" = 'auto_accepted' ORDER BY a."storyId" LIMIT 1}`;
const ROLE_PALETTES = [
  ["", "student", [["studio", "light"], ["studio", "dark"]]],
  ["-investor", "investor", [["terminal", "light"], ["terminal", "dark"]]],
  ["-admin", "admin", [["newsroom", "light"], ["newsroom", "dark"]]],
] as const;
for (const [suffix, session, palettes] of ROLE_PALETTES) {
  ROUTES.push(
    { name: `search${suffix}`, path: "/search?q=said", palettes, ready: ".entry", session },
    { name: `search-landing${suffix}`, path: "/search", palettes, ready: "main h1", session },
    { name: `timeline${suffix}`, path: "/timeline?q=said", palettes, ready: ".entry", session },
    { name: `timeline-lanes${suffix}`, path: "/timeline?q=said&lanes=1", palettes, ready: ".timeline-lane", session },
    { name: `timeline-landing${suffix}`, path: "/timeline", palettes, ready: "main h1", session },
    { name: `story-timeline${suffix}`, path: STORY_WITH_MOST_MEMBERS, palettes, ready: "#timeline .entry", region: "#timeline", session },
  );
}

// S01-13: the Student dashboard whole, and the Admin dashboard by region. The Admin page's other registers are
// placeholders until S01-15, S01-19, S01-21 and S01-22 (the parity map names each), so its full-page height differs by
// design: the head and the three registers this ticket ports are compared, each by its heading.
const adminRegister = (heading: string) => `section.dash-register:has(> .dash-register-head > h2:text-is("${heading}"))`;
ROUTES.push(
  { name: "dashboard-student", path: "/dashboard/student", palettes: ROLE_PALETTES[0][2], ready: ".dash-register", session: "student" },
  { name: "dashboard-admin-head", path: "/dashboard/admin", palettes: ROLE_PALETTES[2][2], ready: ".dash-head", region: ".dash-head", session: "admin" },
  { name: "dashboard-admin-accounts", path: "/dashboard/admin", palettes: ROLE_PALETTES[2][2], ready: ".dash-counts", region: adminRegister("Accounts"), session: "admin" },
  { name: "dashboard-admin-counts", path: "/dashboard/admin", palettes: ROLE_PALETTES[2][2], ready: ".dash-counts", region: adminRegister("Corpus counts"), session: "admin" },
  {
    name: "dashboard-admin-publishers",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Publishers")} .entry`,
    region: adminRegister("Publishers"),
    isolate: true,
    session: "admin",
  },
  // S01-16: the Investor dashboard whole, and the market panel of a Story whose accepted members resolve to a Ticker, by
  // region (Mock market, so the figures are fixed).
  { name: "dashboard-investor", path: "/dashboard/investor", palettes: ROLE_PALETTES[1][2], ready: ".dash-register .entry, .dash-register .state-empty", session: "investor" },
  {
    name: "story-market-investor",
    path: STORY_WITH_TICKER,
    palettes: ROLE_PALETTES[1][2],
    ready: 'section[aria-label="Investor panel"]',
    region: 'section[aria-label="Investor panel"]',
    isolate: true,
    session: "investor",
  },
  // S01-19: the two ingestion registers by region, and the run page a count links into (the run with the most linked rows).
  {
    name: "dashboard-admin-connectors",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Ingestion connectors")} .entry`,
    region: adminRegister("Ingestion connectors"),
    session: "admin",
  },
  {
    name: "dashboard-admin-ingestion-runs",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Ingestion runs")} .entry`,
    region: adminRegister("Ingestion runs"),
    session: "admin",
  },
  // S01-21: the three clustering registers by region. The pass has not run on a fresh clone, so the runs register reads whatever
  // the template holds; the review and merge registers read the template's pending proposals and merge records.
  {
    name: "dashboard-admin-clustering-runs",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Clustering runs")} .entry, ${adminRegister("Clustering runs")} .state-empty`,
    region: adminRegister("Clustering runs"),
    session: "admin",
  },
  // S01-22: the two Entity registers by region. The template holds resolution runs and a merge queue, so both read real rows.
  {
    name: "dashboard-admin-entity-runs",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Entity resolution runs")} .entry, ${adminRegister("Entity resolution runs")} .state-empty`,
    region: adminRegister("Entity resolution runs"),
    session: "admin",
  },
  {
    name: "dashboard-admin-entity-review",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Entity merge review")} .entry, ${adminRegister("Entity merge review")} .state-empty`,
    region: adminRegister("Entity merge review"),
    session: "admin",
  },
  {
    name: "dashboard-admin-clustering-review",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Clustering review")} .entry, ${adminRegister("Clustering review")} .state-empty`,
    region: adminRegister("Clustering review"),
    session: "admin",
  },
  {
    name: "dashboard-admin-story-merge",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Story merge")} input[placeholder^="Type a Story title"]`,
    region: adminRegister("Story merge"),
    // The region is 109.61px tall on both apps, but the reference still has the Entity registers above it (S01-22 was a placeholder
    // on web/), so its fractional top edge differed and the screenshot rounded to 111 px on one side and 110 on the other (S01-22 ported them).
    isolate: true,
    session: "admin",
  },
  {
    name: "admin-ingestion-run",
    path: `/admin/ingestion-runs/{sql:SELECT "ingestionRunId" FROM articles WHERE "ingestionRunId" IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1}`,
    palettes: ROLE_PALETTES[2][2],
    ready: "main.index .entry",
    session: "admin",
  },
  {
    name: "dashboard-admin-prompts",
    path: "/dashboard/admin",
    palettes: ROLE_PALETTES[2][2],
    ready: `${adminRegister("Prompt versions")} .entry`,
    region: adminRegister("Prompt versions"),
    isolate: true,
    session: "admin",
  },
);

// S01-17: the four Brief pages. The template Student owns one Brief, with a restored cover image; the Investor owns none, so
// the Investor's index is the empty state (its call to action) and its form is the blank one. Light at 1440px is the smoke
// shot a ticket owes; the other widths and palettes are S01-26's.
// A form renders before the identity query settles; the role-specific nav entry says the shell is whole too.
const SHELL_READY = `body:has(.site-nav a[href="/briefs"])`;
const STUDENT_BRIEF = `{sql:SELECT id FROM intelligence_briefs WHERE "coverImageKey" IS NOT NULL ORDER BY id LIMIT 1}`;
ROUTES.push(
  { name: "briefs", path: "/briefs", palettes: ROLE_PALETTES[0][2], ready: ".entry-cover img", session: "student" },
  { name: "briefs-investor", path: "/briefs", palettes: ROLE_PALETTES[1][2], ready: ".state-empty", session: "investor" },
  // Two regions, not one page: the rail's hairlines land a device pixel apart on the full page although every measured box
  // is identical (D71), so the rail is isolated at the origin and the mast is compared on its own.
  { name: "brief-mast", path: `/briefs/${STUDENT_BRIEF}`, palettes: ROLE_PALETTES[0][2], ready: ".record-plate img", region: ".record-mast", session: "student" },
  { name: "brief", path: `/briefs/${STUDENT_BRIEF}`, palettes: ROLE_PALETTES[0][2], ready: ".record-plate img", region: ".page-rail", isolate: true, session: "student" },
  { name: "brief-new", path: "/briefs/new", palettes: ROLE_PALETTES[0][2], ready: SHELL_READY + " form", session: "student" },
  { name: "brief-new-investor", path: "/briefs/new", palettes: ROLE_PALETTES[1][2], ready: SHELL_READY + " form", session: "investor" },
  { name: "brief-edit", path: `/briefs/${STUDENT_BRIEF}/edit`, palettes: ROLE_PALETTES[0][2], ready: ".form-plate img", session: "student" },
);

// S01-18: /study. The template Student owns 13 due cards, so the page shows the first question with its answer hidden, the
// rail counts, and the full deck below it. Light at 1440px is the smoke shot a ticket owes; the other widths and palettes are
// S01-26's. The card is wall-clock free (every card is due), so nothing is masked.
ROUTES.push({ name: "study", path: "/study", palettes: ROLE_PALETTES[0][2], ready: ".study-card", session: "student" });

// S01-18 review: the restored Student desk and analysis command, including the controls removed from story-analysis shots.
const STUDENT_ANALYSIS_PATH = ROUTES.find((route) => route.name === "story-analysis")!.path;
ROUTES.push(
  {
    name: "story-study-desk", path: STUDENT_ANALYSIS_PATH, palettes: ROLE_PALETTES[0][2], session: "student",
    ready: 'section[aria-label="Student panel"] .record-actions',
    region: 'section.record-section:has(> h2:text-is("Your desk"))', isolate: true,
  },
  {
    name: "story-flashcard-command", path: STUDENT_ANALYSIS_PATH, palettes: ROLE_PALETTES[0][2], session: "student",
    ready: 'section.record-section:has(> h2:text-is("Analysis")) .record-actions:has(> button:text-is("Make flashcards"))',
    region: '.record-actions:has(> button:text-is("Make flashcards"):not(:has(svg)))', isolate: true,
  },
);

// S01-26 compares complete pages as well as the earlier ticket regions.
for (const [suffix, session, palettes] of ROLE_PALETTES) {
  const completed = ROUTES.find((route) => route.name === `story-analysis${suffix}`)!;
  ROUTES.push(
    { name: `status-signed-in${suffix}`, path: "/status", palettes, session, ready: "main h1", mask: ["main dl time"] },
    { name: `story-full${suffix}`, path: STORY_WITH_MOST_MEMBERS, palettes, session, ready: "#timeline .entry" },
    { name: `story-completed-full${suffix}`, path: completed.path, palettes, session, ready: `body:has(${completed.ready}) #timeline .entry` },
    { name: `dashboard-redirect${suffix}`, path: "/dashboard", palettes, session,
      ready: session === "admin" ? `${adminRegister("Entity merge review")} .entry` : ".dash-register" },
    { name: `timeline-redirect${suffix}`, path: "/search/timeline?q=said&lanes=1", palettes, session, ready: ".timeline-lane" },
  );
  if (session !== "student") {
    for (const name of ["graph", "graph-entity"]) {
      const route = ROUTES.find((candidate) => candidate.name === name)!;
      ROUTES.push({ ...route, name: `${name}${suffix}`, session, palettes });
    }
  }
}
ROUTES.push(
  { name: "dashboard-admin-full", path: "/dashboard/admin", palettes: ROLE_PALETTES[2][2], session: "admin", ready: `${adminRegister("Entity merge review")} .entry` },
  { name: "brief-full", path: `/briefs/${STUDENT_BRIEF}`, palettes: ROLE_PALETTES[0][2], session: "student", ready: ".record-plate img" },
  { name: "brief-full-investor", path: `/briefs/${INVESTOR_BRIEF_ID}`, palettes: ROLE_PALETTES[1][2], session: "investor", ready: ".record-note", investorBrief: true },
  { name: "brief-edit-investor", path: `/briefs/${INVESTOR_BRIEF_ID}/edit`, palettes: ROLE_PALETTES[1][2], session: "investor", ready: "form", investorBrief: true },
);
