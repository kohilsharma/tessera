"use client";

import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { ApiError, getAdminUsers, USER_ROLES, type UserRole } from "@/api/client";
import { DateStamp, Entry, EntryRegister, FilterRegister, IndexPage } from "@/components/indexArchetype";
import { EmptyState, PendingState, RefusedState, RetryableError } from "@/components/uiStates";

const roleLabels: Record<UserRole, string> = { student: "Student", investor: "Investor", admin: "Admin" };

// useSearchParams needs a boundary above it for the static build; the fallback is the page's own pending state.
export default function AdminUsersPage() {
  return (
    <Suspense fallback={<main><PendingState>Loading users…</PendingState></main>}>
      <AdminUserIndex />
    </Suspense>
  );
}

function AdminUserIndex() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  // Pushes the new address, as the reference's setSearchParams did.
  const setParams = (next: URLSearchParams) => router.push(next.size > 0 ? `${pathname}?${next}` : pathname);
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const q = params.get("q") ?? "";
  const role = params.get("role") as UserRole | "";
  const active = params.get("active");
  const query = useQuery({
    queryKey: ["admin-users", { page, q, role, active }],
    queryFn: () => getAdminUsers({ page, q: q || undefined, role: role || undefined, active: active === null || active === "" ? undefined : active === "true" }),
  });
  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params.toString());
    value ? next.set(key, value) : next.delete(key);
    next.delete("page");
    setParams(next);
  };
  return (
    <IndexPage title="Users">
      <FilterRegister label="Filter users">
        <label className="filter-field">Search <input type="search" value={q} onChange={(e) => update("q", e.target.value)} /></label>{" "}
        <label className="filter-field">Role <select value={role} onChange={(e) => update("role", e.target.value)}><option value="">All roles</option>{USER_ROLES.map((item) => <option key={item} value={item}>{roleLabels[item]}</option>)}</select></label>{" "}
        <label className="filter-field">Status <select value={active ?? ""} onChange={(e) => update("active", e.target.value)}><option value="">All accounts</option><option value="true">Active</option><option value="false">Deactivated</option></select></label>
      </FilterRegister>
      {query.isPending && <PendingState>Loading users…</PendingState>}
      {query.isError && (query.error instanceof ApiError && query.error.status === 403 ? <RefusedState role="your role">{query.error.message}</RefusedState> : <RetryableError message={query.error.message} onRetry={() => query.refetch()} retrying={query.isFetching} />)}
      {query.isSuccess && query.data.items.length === 0 && <EmptyState><p>No users match these filters.</p></EmptyState>}
      {query.isSuccess && query.data.items.length > 0 && (
        <EntryRegister envelope={query.data} onGoToPage={(next) => { const nextParams = new URLSearchParams(params.toString()); nextParams.set("page", String(next)); setParams(nextParams); }}>
          {query.data.items.map((user) => <Entry key={user.id} to={`/admin/users/${user.id}`} title={user.email} meta={[{ term: "Role", value: roleLabels[user.role] }, { term: "Status", value: user.active ? "Active" : "Deactivated" }, { term: "Created", value: <DateStamp iso={user.createdAt} /> }]} />)}
        </EntryRegister>
      )}
    </IndexPage>
  );
}
