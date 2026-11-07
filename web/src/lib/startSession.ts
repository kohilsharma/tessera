import { getMe, type User } from "@/api/client";
import { getQueryClient } from "@/lib/queryClient";
import { writeRoleHint } from "@/lib/session";
import { applyTheme, transitionTheme, writeModeHint } from "@/lib/theme";

// The one seam where a session begins, after Clerk has signed the visitor in: read the local
// user, seed ["me"] so ThemeSync, IdentityMenu and the dashboard redirect do not each wait on
// another round trip, and repaint as the signed-in role's product (#75).
// A Clerk user with no local account makes getMe redirect to /register; this then never returns.
export async function startSession(animate: boolean): Promise<User> {
  const me = await getMe();
  const queryClient = getQueryClient();
  // Keyed by nothing but the query key, so ["me"] would otherwise survive into the next identity.
  queryClient.clear();
  queryClient.setQueryData(["me"], me);
  writeModeHint(me.colorMode);
  writeRoleHint(me.role);
  (animate ? transitionTheme : applyTheme)(me.role, me.colorMode);
  return me;
}
