"use client";

import { useCallback } from "react";
import { useRouter } from "next/navigation";
import { useClerk } from "@clerk/nextjs";
import { getQueryClient } from "@/lib/queryClient";
import { clearRoleHint } from "@/lib/session";
import { applyTheme, cancelThemeTransition, readModeHint } from "@/lib/theme";

// The reference's logout(): forget the identity, put the signed-out theme back at once, leave.
// The mode hint is kept: it is a fact about this device, and flipping the login page to light
// behind a reader who chose dark reads as a bug rather than as a sign-out.
export function useSignOut() {
  const { signOut } = useClerk();
  const router = useRouter();
  return useCallback(async () => {
    clearRoleHint();
    getQueryClient().clear();
    cancelThemeTransition();
    applyTheme(null, readModeHint());
    try {
      await signOut();
    } catch {
      // the Clerk user may already be deleted (account deletion ends here too); leave either way
    }
    router.push("/login");
  }, [signOut, router]);
}
