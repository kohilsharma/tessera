"use client";

// Ported unchanged from frontend/src/pages/DashboardShell.tsx (S01-13).
import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { PendingState } from "@/components/uiStates";
import DashboardError from "./DashboardError";

// The loading/error half of every dashboard, in one place. isPending rather than isLoading: a paused query (the browser
// went offline) is pending with isLoading false, so an isLoading branch falls straight through to a render with no data.
// Passing data to children only on success is what removes the `data!` asserts.
export default function DashboardShell<T>({
  query,
  children,
}: {
  query: UseQueryResult<T, Error>;
  children: (data: T) => ReactNode;
}) {
  if (query.isPending)
    return (
      <main>
        <PendingState>Loading your dashboard…</PendingState>
      </main>
    );
  if (query.isError) return <DashboardError message={query.error.message} />;
  return <>{children(query.data)}</>;
}
