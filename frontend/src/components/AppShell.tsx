import { NavLink, Outlet } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import Wordmark from "./Wordmark";
import IdentityMenu from "./IdentityMenu";
import { getMe, type UserRole } from "../api/client";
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
        <Outlet />
      </div>
    </>
  );
}
