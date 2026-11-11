"use client";

// Ported from frontend/src/pages/RoleDashboard.tsx (S01-13). The route param comes from `useParams`.
import type { ComponentType } from "react";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { getMe, type UserRole } from "@/api/client";
import { DashboardOnward, DashboardPage, DashboardRegister } from "@/components/dashboardArchetype";
import { NoticeState } from "@/components/uiStates";
import AdminDashboard from "../AdminDashboard";
import DashboardError from "../DashboardError";
import DashboardShell from "../DashboardShell";
import StudentDashboard from "../StudentDashboard";

// The Investor dashboard (watchlist, sectors, comparable Stories) and its endpoint belong to S01-16 (#135); the role
// keeps its dashboard route and chrome until then.
function InvestorDashboard() {
  return (
    <DashboardPage
      role="investor"
      folio="Investor dashboard"
      title="Watchlist"
      dek="What you follow and what is ready to read comparatively. Counts are live, not forecasts."
    >
      <DashboardRegister heading="Watchlist" folio="not on the new stack yet">
        <NoticeState>The Investor dashboard arrives with S01-16 (#135).</NoticeState>
      </DashboardRegister>
      <DashboardOnward
        links={[
          { to: "/stories", label: "Browse Stories" },
          { to: "/search", label: "Search the corpus" },
        ]}
      />
    </DashboardPage>
  );
}

// One map instead of one route per role: adding a role is an entry here, not an edit elsewhere.
const DASHBOARDS: Record<UserRole, ComponentType> = {
  student: StudentDashboard,
  investor: InvestorDashboard,
  admin: AdminDashboard,
};

// The API's require_role is the real guard (a hand-crafted request still gets a 403); this only spares a user a 403 they
// can do nothing about, so a role they do not hold never renders that dashboard's chrome. It also catches a role the app
// has no dashboard for, which would otherwise render blank.
export default function RoleDashboard() {
  const { role } = useParams<{ role: string }>();
  const query = useQuery({ queryKey: ["me"], queryFn: getMe });

  return (
    <DashboardShell query={query}>
      {(me) => {
        const Dashboard = role === me.role ? DASHBOARDS[me.role] : undefined;
        if (!Dashboard) {
          // "an investor", "a student": the role names are a closed set, so the first letter decides the article
          // correctly for every one of them.
          const article = /^[aeiou]/.test(me.role) ? "an" : "a";
          return <DashboardError message={`Your account is ${article} ${me.role}, so that dashboard is not yours.`} />;
        }
        return <Dashboard />;
      }}
    </DashboardShell>
  );
}
