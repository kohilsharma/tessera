"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getMe } from "@/api/client";
import { useSignOut } from "@/lib/useSignOut";

// Its own component, not inlined into AppShell's header: primary nav must
// render without waiting on this query, so a loading identity can never hold
// up Stories/Search/My Briefs.
export default function IdentityMenu() {
  const signOut = useSignOut();
  const { data, error, isPending, refetch } = useQuery({ queryKey: ["me"], queryFn: getMe });

  if (isPending) return <span className="identity-placeholder" role="status">…</span>;
  if (error || !data) {
    return (
      <span className="identity-error" role="alert">
        Identity unavailable
        <button type="button" onClick={() => void refetch()}>Retry</button>
      </span>
    );
  }

  return (
    <details className="identity-menu">
      <summary>
        <span className="identity-email">{data.email}</span>
        <span className="role-tag">{data.role}</span>
      </summary>
      <div className="identity-panel">
        {/* First, because it is where the wordmark already goes: the dashboard
            was reachable only by clicking the logo, which nobody discovers. */}
        <Link href="/dashboard">Dashboard</Link>
        <Link href="/account">Account</Link>
        <button type="button" onClick={() => void signOut()}>
          Sign out
        </button>
      </div>
    </details>
  );
}
