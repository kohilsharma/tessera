import type { ReactNode } from "react";
import AppShell from "@/components/AppShell";

// The authenticated route group: the Clerk-aware proxy (src/proxy.ts) already turned signed-out
// visitors away, so every page in here has a session and wears the full chrome.
export default function AuthenticatedLayout({ children }: { children: ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
