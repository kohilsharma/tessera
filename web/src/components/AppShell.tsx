"use client";

import { useLayoutEffect, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import Wordmark from "./Wordmark";
import IdentityMenu from "./IdentityMenu";
import { getMe, type UserRole } from "@/api/client";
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

// The full chrome for authenticated routes: wordmark, primary nav, identity control. The
// authenticated route group's layout wears it once, so no page does. aria-current="page" marks the
// current route, as the reference's NavLink did (the entry and everything beneath it).
// shortcut: the page enters but does not animate out. The reference held the old page with
// AnimatePresence while the new one mounted; the App Router unmounts the old one first. Revisit
// with the first page that needs it.
export default function AppShell({ children }: { children: ReactNode }) {
  // The same ["me"] the identity menu waits on, so the role costs no second
  // request: the query is shared, and the nav settles with the identity.
  const { data } = useQuery({ queryKey: ["me"], queryFn: getMe });
  const links = data ? [...CORE_LINKS, ...ROLE_LINKS[data.role]] : CORE_LINKS;
  const pathname = usePathname();
  const motions = useMotions();
  // Before the entering page draws, not on it: the reader asked for a different
  // page, and the scroll position of the one they left is not information about
  // the one they arrived at.
  useLayoutEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [pathname]);

  return (
    <>
      <header className="site-header">
        <Wordmark to="/dashboard" />
        <nav className="site-nav" aria-label="Primary navigation">
          {links.map(({ to, label, Icon }) => (
            <Link key={to} href={to} aria-current={pathname === to || pathname.startsWith(`${to}/`) ? "page" : undefined}>
              <Icon aria-hidden size={16} /> {label}
            </Link>
          ))}
        </nav>
        <IdentityMenu />
      </header>
      <div className="page-ground">
        {/* flow-root so the page's own top margins (a state's 22px, a section's 44px) start
            inside this wrapper rather than collapsing through it into the ground. */}
        <motion.div key={pathname} {...motions.enter} style={{ display: "flow-root" }}>
          {children}
        </motion.div>
      </div>
    </>
  );
}
