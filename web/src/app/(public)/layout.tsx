import type { ReactNode } from "react";
import Masthead from "@/components/Masthead";

// Signed-out chrome: the wordmark and nothing else. Landing, status, terms, and (S01-05)
// login and register live in this group.
export default function PublicLayout({ children }: { children: ReactNode }) {
  return <Masthead>{children}</Masthead>;
}
