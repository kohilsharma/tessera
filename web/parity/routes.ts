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
  /** Signed-in routes: the role whose session both apps are given (the first such user on each clone). */
  session?: "student" | "investor" | "admin";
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
];
