"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { getMe } from "@/api/client";
import { PendingState, RetryableError } from "@/components/uiStates";

// Login/Register land here rather than on a role-specific route directly: the role only becomes
// known once /auth/me resolves, so this is the one place that decides which of
// /dashboard/{student,investor,admin} to send a user to.
export default function DashboardRedirect() {
  const router = useRouter();
  const query = useQuery({ queryKey: ["me"], queryFn: getMe });
  const role = query.data?.role;

  useEffect(() => {
    if (role) router.replace(`/dashboard/${role}`);
  }, [role, router]);

  if (query.isError)
    return (
      <main>
        <RetryableError
          message={`Could not load your dashboard: ${query.error.message}`}
          onRetry={() => query.refetch()}
          retrying={query.isFetching}
        />
      </main>
    );
  return (
    <main>
      <PendingState>Loading your dashboard…</PendingState>
    </main>
  );
}
