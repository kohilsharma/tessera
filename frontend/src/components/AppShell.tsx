import { useLayoutEffect } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import Wordmark from "./Wordmark";
import IdentityMenu from "./IdentityMenu";
import { getMe, type UserRole } from "../api/client";
import { useMotions } from "./motion";
import {
  Article,
  Binoculars,
  Cards,
  Gear,
  Graph,
  MagnifyingGlass,
  Newspaper,
  Notebook,
  type Icon,
} from "@phosphor-icons/react";

type NavEntry = { to: string; label: string; Icon: Icon };

// #96: an icon per destination, not one. A single iconed entry among five bare ones reads
// as an oversight rather than as emphasis, and the row is the one place in the app a reader
// scans by shape before reading. Each is decorative — `aria-hidden`, so the label stays the
// whole accessible name — because an icon beside its own word tells a screen reader nothing
// the word did not.

// What every signed-in role reaches. Drawn alone while /auth/me is still in
// flight, so the bar never waits on the identity query — and the four together
// are the corpus surfaces, the ways in that no role is denied.
const CORE_LINKS: NavEntry[] = [
  { to: "/stories", label: "Stories", Icon: Newspaper },
  // The article index (chapter 04). Built into the bar now; it 404s until that
  // chapter lands rather than arriving as a later unexplained addition.
  { to: "/articles", label: "Articles", Icon: Article },
  { to: "/search", label: "Search", Icon: MagnifyingGlass },
  { to: "/graph", label: "Graph", Icon: Graph },
];

// What each role adds to the core. An Investor studies the market, not the
// material: no Flashcards. Timeline is a destination for nobody — it stays
// reachable from Search, where chapter 05 puts the interactive reading of a
// query. Six entries is this bar's practical ceiling; a seventh means one of
// these goes.
const ROLE_LINKS: Record<UserRole, NavEntry[]> = {
  student: [
    { to: "/briefs", label: "My Briefs", Icon: Notebook },
    { to: "/study", label: "Flashcards", Icon: Cards },
  ],
  investor: [
    { to: "/briefs", label: "My Briefs", Icon: Notebook },
    // The watchlist section of the investor dashboard until chapter 06 gives
    // it a route of its own.
    { to: "/dashboard/investor", label: "Watchlist", Icon: Binoculars },
  ],
  admin: [{ to: "/dashboard/admin", label: "Admin", Icon: Gear }],
};

// The full chrome for authenticated routes — wordmark, primary nav, identity
// control — applied once at the route table (App.tsx) rather than by each
// page. NavLink marks the current route with aria-current="page" on its own.
export default function AppShell() {
  // The same ["me"] the identity menu waits on, so the role costs no second
  // request: the query is shared, and the nav settles with the identity.
  const { data } = useQuery({ queryKey: ["me"], queryFn: getMe });
  const links = data ? [...CORE_LINKS, ...ROLE_LINKS[data.role]] : CORE_LINKS;
  const location = useLocation();
  const motions = useMotions();
  // Before the entering page draws, not on it: the reader asked for a different
  // page, and the scroll position of the one they left is not information about
  // the one they arrived at. useLayoutEffect so the reset happens before the
  // first paint of the enter animation — resetting afterwards would animate the
  // rise from wherever the last page was scrolled to.
  useLayoutEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [location.pathname]);

  return (
    <>
      <header className="site-header">
        <Wordmark to="/dashboard" />
        <nav className="site-nav" aria-label="Primary navigation">
          {links.map(({ to, label, Icon }) => (
            <NavLink key={to} to={to}>
              <Icon aria-hidden size={16} /> {label}
            </NavLink>
          ))}
        </nav>
        <IdentityMenu />
      </header>
      <div className="page-ground">
        {/* The route transition (chapter 02): only the page moves, never the
            chrome — the header above and the rail inside each page arrive with
            the content they belong to, so a navigation is one thing changing
            rather than three. `popLayout` rather than `wait` so the new page
            mounts immediately and its queries start on navigation, not after
            the old page's exit finishes: a transition that delays data is a
            transition the reader pays for. The exiting page is popped out of
            flow, which is why .page-ground is its positioned ancestor. */}
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.div
            key={location.pathname}
            {...motions.enter}
            {...motions.exit}
            // flow-root so the page's own top margins (a state's 22px, a
            // section's 44px) start inside this wrapper rather than collapsing
            // through it into the ground, where the two would disagree.
            style={{ display: "flow-root" }}
          >
            <Outlet />
          </motion.div>
        </AnimatePresence>
      </div>
    </>
  );
}
