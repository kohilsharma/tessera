import type { ReactNode } from "react";
import { auth } from "@clerk/nextjs/server";
import { redirect } from "next/navigation";
import AppShell from "@/components/AppShell";

// Second check for a full request the proxy matcher misses. Layouts do not re-run on client
// navigation, so the API's own role guard is what keeps data closed.
export default async function AuthenticatedLayout({ children }: { children: ReactNode }) {
  const { isAuthenticated } = await auth();
  if (!isAuthenticated) redirect("/login");

  return <AppShell>{children}</AppShell>;
}
