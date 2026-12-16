import type { ReactNode } from "react";
import { auth } from "@clerk/nextjs/server";
import { redirect } from "next/navigation";
import AppShell from "@/components/AppShell";

// Check the session here too, in case a request bypasses the proxy matcher.
export default async function AuthenticatedLayout({ children }: { children: ReactNode }) {
  const { isAuthenticated } = await auth();
  if (!isAuthenticated) redirect("/login");

  return <AppShell>{children}</AppShell>;
}
