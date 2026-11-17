"use client";

import { Suspense } from "react";
import { useQuery } from "@tanstack/react-query";
import { getAdminUsers, USER_ROLES, type UserRole } from "@/api/client";
import { DateStamp, Entry, EntryRegister, FilterRegister, IndexPage } from "@/components/indexArchetype";
import { useListQueryParams } from "@/components/listControls";
import { IndexState } from "@/components/queryState";
import { PendingState } from "@/components/uiStates";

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
  const list = useListQueryParams();
  const { page } = list;
  const q = list.get("q");
  const role = list.get("role") as UserRole | "";
  const active = list.get("active");
  const query = useQuery({
    queryKey: ["admin-users", { page, q, role, active }],
    queryFn: () => getAdminUsers({ page, q: q || undefined, role: role || undefined, active: active === "" ? undefined : active === "true" }),
  });
  return (
    <IndexPage title="Users">
      <FilterRegister label="Filter users">
        <label className="filter-field">Search <input type="search" value={q} onChange={(e) => list.updateFilter("q", e.target.value)} /></label>{" "}
        <label className="filter-field">Role <select value={role} onChange={(e) => list.updateFilter("role", e.target.value)}><option value="">All roles</option>{USER_ROLES.map((item) => <option key={item} value={item}>{roleLabels[item]}</option>)}</select></label>{" "}
        <label className="filter-field">Status <select value={active} onChange={(e) => list.updateFilter("active", e.target.value)}><option value="">All accounts</option><option value="true">Active</option><option value="false">Deactivated</option></select></label>
      </FilterRegister>
      <IndexState query={query} pending="Loading users…" refused empty={<p>No users match these filters.</p>} />
      {query.isSuccess && query.data.items.length > 0 && (
        <EntryRegister envelope={query.data} onGoToPage={list.goToPage}>
          {query.data.items.map((user) => <Entry key={user.id} to={`/admin/users/${user.id}`} title={user.email} meta={[{ term: "Role", value: roleLabels[user.role] }, { term: "Status", value: user.active ? "Active" : "Deactivated" }, { term: "Created", value: <DateStamp iso={user.createdAt} /> }]} />)}
        </EntryRegister>
      )}
    </IndexPage>
  );
}
