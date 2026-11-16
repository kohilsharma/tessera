import type { User } from "./client";
import { API_ORIGIN } from "./origin";

// The root layout runs on the server, where authFetch (window, Clerk client token) cannot. This is
// its one read of /auth/me; the browser keeps using getMe. `null` is "the API did not answer", so
// the caller falls back to the stored hints and the page's own error states.
export async function getMeOnServer(token: string): Promise<Pick<User, "role" | "colorMode"> | null> {
  try {
    const response = await fetch(`${API_ORIGIN}/api/v1/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}
