import { clearRoleHint, endClerkSession, getSessionToken } from "@/lib/session";
import type { ColorMode } from "@/lib/theme";

// The one fetch layer, ported from frontend/src/api/client.ts (S01-04). Every path is
// same-origin /api/v1; next.config.ts rewrites it to FastAPI. Only the shared plumbing
// and the calls the first two pages make are here: each page ticket adds its own
// endpoints beside them, through getJson / getJsonOrNull / sendJson, so the
// error-to-ApiError mapping stays in one place.

export type HealthResponse = {
  status: "ok" | "error";
  db: "ok" | "error";
  timestamp: string;
};

async function parseErrorMessage(res: Response, whenUnreadable: string): Promise<string> {
  try {
    const body = await res.json();
    return typeof body?.error === "string" ? body.error : whenUnreadable;
  } catch {
    return whenUnreadable;
  }
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export async function getHealth(): Promise<HealthResponse> {
  const res = await fetch("/api/v1/health");
  if (!res.ok) throw new Error(await parseErrorMessage(res, `Health check failed: ${res.status}`));
  return res.json();
}

// Mirrors the role split in backend/src/entities/User.ts: admin is assigned, so
// it is a role a user can hold but never one they can register as.
export const REGISTRABLE_ROLES = ["student", "investor"] as const;
export const USER_ROLES = [...REGISTRABLE_ROLES, "admin"] as const;
export type RegistrableRole = (typeof REGISTRABLE_ROLES)[number];
export type UserRole = (typeof USER_ROLES)[number];
export type User = { id: string; email: string; role: UserRole; colorMode: ColorMode; active: boolean };
export type AdminUser = User & { createdAt: string };
export type ListEnvelope<T> = { items: T[]; page: number; pageSize: number; total: number; totalPages: number };

// The body the API gives a valid Clerk session that has no local `users` row yet (the reference's
// message for a deleted user). The page that finishes registration is where that visitor goes.
export const NO_LOCAL_ACCOUNT = "Token identifies a user that no longer exists";
export const ACCOUNT_EXISTS = "An account already exists for this sign-in";

// Attaches the Clerk session token as a bearer header (never a cookie, so the API has no CSRF
// surface) and handles a 401 as the reference did: a signed-in visitor with no local account
// goes to finish registering; anything else ends the session and goes to /login.
// shortcut: hard navigation, because this runs outside the React tree; swap for the router
// once an auth context makes the session reactive.
export async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getSessionToken();
  // new Headers(), not object spread: spreading a Headers instance yields {} and
  // would silently drop a caller's headers.
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(path, { ...init, headers });
  if (res.status === 401) await leaveAfterUnauthorized(res);
  return res;
}

// Not redirecting from the page it would redirect to: /register itself reads /auth/me to decide
// whether to show the form or the finish step, and a loop there would never settle.
async function leaveAfterUnauthorized(res: Response): Promise<void> {
  const here = window.location.pathname;
  if ((await parseErrorMessage(res.clone(), "")) === NO_LOCAL_ACCOUNT) {
    if (here !== "/register") window.location.assign("/register");
    return;
  }
  clearRoleHint();
  await endClerkSession();
  if (here !== "/login") window.location.assign("/login");
}

export async function getMe(): Promise<User> {
  const res = await authFetch("/api/v1/auth/me");
  if (!res.ok) throw new Error(await parseErrorMessage(res, "Could not load current user"));
  return res.json();
}

// Every list endpoint takes the same optional filter/sort/page params, so they
// serialise the same way: skip undefined, stringify the rest.
export function toQueryString(params: Record<string, unknown>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  const suffix = query.toString();
  return suffix ? `?${suffix}` : "";
}

export async function getJson<T>(path: string, errorMessage: string): Promise<T> {
  const res = await authFetch(path);
  if (!res.ok) throw new ApiError(await parseErrorMessage(res, errorMessage), res.status);
  return res.json();
}

// `null` for a 404 rather than an error, where the caller has an emptiness to draw and a
// failure would be the wrong treatment for it: a record that is gone is not a request that
// broke. Only 404 — every other status is still an error, so a 500 never reads as "nothing
// here".
export async function getJsonOrNull<T>(path: string, errorMessage: string): Promise<T | null> {
  const res = await authFetch(path);
  if (res.status === 404) return null;
  if (!res.ok) throw new ApiError(await parseErrorMessage(res, errorMessage), res.status);
  return res.json();
}

export async function sendJson<T>(
  method: "POST" | "PATCH" | "DELETE",
  path: string,
  body: unknown,
  errorMessage: string,
): Promise<T> {
  const res = await authFetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new ApiError(await parseErrorMessage(res, errorMessage), res.status);
  if (res.status === 204) return undefined as T;
  return res.json();
}

// Clerk signs people in; this completes the local half. The role is the only thing the body
// carries: the email comes from Clerk's verified primary address, so it cannot be claimed.
export function completeRegistration(role: RegistrableRole): Promise<{ user: User }> {
  return sendJson("POST", "/api/v1/auth/register", { role }, "Registration failed");
}

export function updateColorMode(colorMode: ColorMode): Promise<User> {
  return sendJson("PATCH", "/api/v1/auth/me", { colorMode }, "Could not save your appearance");
}

// Called after Clerk has verified the new address: the local row follows the sign-in service.
export function updateEmail(email: string): Promise<User> {
  return sendJson("PATCH", "/api/v1/auth/me", { email }, "Could not save your email");
}

export function updatePassword(currentPassword: string, newPassword: string): Promise<User> {
  return sendJson("PATCH", "/api/v1/auth/me", { currentPassword, newPassword }, "Could not change your password");
}

// Deletes the local account (owned rows cascade), then the Clerk user. The caller ends the session.
export function deleteAccount(currentPassword: string): Promise<void> {
  return sendJson("DELETE", "/api/v1/auth/me", { currentPassword }, "Could not delete your account");
}

export type AdminUserListParams = { page?: number; pageSize?: number; role?: UserRole; active?: boolean; q?: string };

export function getAdminUsers(params: AdminUserListParams = {}): Promise<ListEnvelope<AdminUser>> {
  return getJson(`/api/v1/admin/users${toQueryString(params)}`, "Could not load users");
}

export function getAdminUser(id: string): Promise<AdminUser | null> {
  return getJsonOrNull(`/api/v1/admin/users/${id}`, "Could not load this user");
}

export function updateAdminUser(id: string, input: Partial<Pick<AdminUser, "role" | "active">>): Promise<AdminUser> {
  return sendJson("PATCH", `/api/v1/admin/users/${id}`, input, "Could not update this user");
}

export function deleteAdminUser(id: string): Promise<void> {
  return sendJson("DELETE", `/api/v1/admin/users/${id}`, undefined, "Could not delete this account");
}
