import type { ReactNode } from "react";

// Placeholder for the authenticated route group (S01-06). It will hold the AppShell and
// the Clerk session guard that the reference's RequireAuth + AppShell pair provides; the
// signed-in pages land in this folder as they are ported. Nothing routes here yet.
export default function AuthenticatedLayout({ children }: { children: ReactNode }) {
  return children;
}
