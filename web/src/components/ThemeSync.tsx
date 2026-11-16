"use client";

import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { getMe } from "@/api/client";
import { useAuth } from "@clerk/nextjs";
import { readRoleHint, writeRoleHint } from "@/lib/session";
import { applyTheme, writeModeHint, readModeHint, ROLE_THEMES } from "@/lib/theme";

/**
 * Renders nothing; keeps <html> wearing the signed-in reader's theme (#75).
 *
 * It sits in Providers, beside the routes rather than inside one, because the theme
 * is a property of the session rather than of any route — the attribute must be
 * right on /login too.
 *
 * `enabled` is load-bearing: a signed-out visitor who asks /auth/me gets a 401,
 * and authFetch answers a 401 by hard-navigating to /login. Unguarded, that is a
 * redirect loop on the login page itself.
 */
export function ThemeSync() {
  const { isSignedIn } = useAuth();
  const { data } = useQuery({ queryKey: ["me"], queryFn: getMe, enabled: !!isSignedIn });

  // The stored role hint is what the inline theme script (lib/themeScript.ts) already painted with;
  // it holds until the server's answer arrives, so a reload never flashes the signed-out theme.
  // Once Clerk says nobody is signed in, a leftover hint is not trusted.
  const role = data?.role ?? (isSignedIn === false ? null : readRoleHint());
  const mode = data?.colorMode ?? readModeHint();

  useEffect(() => {
    if (data?.role) writeRoleHint(data.role);
  }, [data?.role]);

  useEffect(() => {
    // The head already painted the session palette; stored hints may belong to the previous account.
    const pending = isSignedIn !== false && !data;
    const html = document.documentElement;
    const activeRole = pending ? Object.entries(ROLE_THEMES).find(([, theme]) => theme === html.dataset.theme)?.[0] : role;
    const activeMode = pending ? html.dataset.colorMode : mode;
    if (!pending) {
      writeModeHint(mode);
      applyTheme(role, mode);
    }
    if (activeMode !== "system") return;

    // Only 'system' tracks the OS. The listener is the whole reason this is a
    // component and not a one-shot call in the theme script.
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!media) return;
    const onChange = () => applyTheme(activeRole, "system");
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [role, mode, data, isSignedIn]);

  return null;
}
