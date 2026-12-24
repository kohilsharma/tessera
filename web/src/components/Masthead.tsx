import type { ReactNode } from "react";
import Wordmark from "./Wordmark";

// Wordmark-only chrome for sign-in, register, terms, and status: a signed-out
// visitor has nowhere else in the app to go yet, so no primary nav. The public route
// group's layout wears it; the reference's version took an <Outlet />.
export default function Masthead({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="site-header site-header--masthead">
        <Wordmark to="/login" />
      </header>
      <div className="page-ground">{children}</div>
    </>
  );
}
