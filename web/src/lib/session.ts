// Identity on the client: Clerk holds the session, the local `users` row holds the role.
//
// The Clerk session token carries no role (a claim could never grant one; the API reads the
// local row on every request), so the one job that cannot wait for a round trip, painting the
// right theme before React mounts (#75), reads a hint instead. The hint is written when
// /auth/me answers and cleared at sign-out. It is a display aid, never a security decision.
export const ROLE_HINT_KEY = "tessera_role";

export function readRoleHint(): string | null {
  if (typeof window === "undefined") return null; // server render: no storage
  try {
    return localStorage.getItem(ROLE_HINT_KEY);
  } catch {
    return null;
  }
}

export function writeRoleHint(role: string): void {
  try {
    localStorage.setItem(ROLE_HINT_KEY, role);
  } catch {
    // storage blocked: the theme just waits for /auth/me
  }
}

export function clearRoleHint(): void {
  try {
    localStorage.removeItem(ROLE_HINT_KEY);
  } catch {
    // nothing to clear
  }
}

// The slice of window.Clerk the fetch layer needs, which runs outside the React tree.
export type ClerkGlobal = {
  loaded?: boolean;
  load?: () => Promise<void>;
  session?: { getToken: () => Promise<string | null> } | null;
  signOut?: (options?: { redirectUrl?: string }) => Promise<void>;
};

function clerk(): ClerkGlobal | undefined {
  return typeof window === "undefined" ? undefined : (window as unknown as { Clerk?: ClerkGlobal }).Clerk;
}

// Clerk loads after the page's own code starts: a query fired in the first effects would find no
// window.Clerk, send no token, and the 401 would bounce a signed-in visitor to /login (where the
// proxy bounces them straight back). Once <ClerkLoadSignal /> is on the page the fetch layer waits
// for Clerk, but never forever: a Clerk that cannot load behaves as signed out.
const CLERK_LOAD_TIMEOUT_MS = 10_000;
let expectClerk = false;
let markLoaded: () => void = () => {};
const clerkLoaded = new Promise<void>((resolve) => (markLoaded = resolve));

export function expectClerkLoad(): void {
  expectClerk = true;
}

export function clerkHasLoaded(): void {
  markLoaded();
}

/** The current Clerk session token, or null when signed out (or Clerk is not up). */
export async function getSessionToken(): Promise<string | null> {
  if (expectClerk) {
    await Promise.race([clerkLoaded, new Promise<void>((resolve) => setTimeout(resolve, CLERK_LOAD_TIMEOUT_MS))]);
  }
  const instance = clerk();
  if (!instance) return null;
  if (!instance.loaded) await instance.load?.();
  return (await instance.session?.getToken()) ?? null;
}

export async function endClerkSession(): Promise<void> {
  try {
    await clerk()?.signOut?.();
  } catch {
    // the session may already be gone (a deleted user); the page leaves either way
  }
}
