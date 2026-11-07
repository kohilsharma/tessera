"use client";

import type { ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { getQueryClient } from "@/lib/queryClient";
import ClerkLoadSignal from "./ClerkLoadSignal";
import { ThemeSync } from "./ThemeSync";

// The one client provider. getQueryClient() hands back the same client on every render
// in the browser, so a re-render never throws the cache away. ThemeSync sits beside the
// children, not inside a route: the theme belongs to the session, and the attribute must
// be right on every page.
export default function Providers({ children }: { children: ReactNode }) {
  const queryClient = getQueryClient();
  return (
    <QueryClientProvider client={queryClient}>
      <ClerkLoadSignal />
      <ThemeSync />
      {children}
    </QueryClientProvider>
  );
}
