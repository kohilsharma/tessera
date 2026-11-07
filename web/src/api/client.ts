import { clearToken, getToken } from "@/lib/token";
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

// Attaches the bearer token and, on a 401 (missing, expired, or pointing at a
// deleted user), drops it and sends the user to /login — there is no refresh
// flow to recover a session silently (ADR-0013).
// shortcut: hard navigation, because this runs outside the React tree; S01-06 replaces
// the whole token path with Clerk.
export async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getToken();
  // new Headers(), not object spread: spreading a Headers instance yields {} and
  // would silently drop a caller's headers.
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(path, { ...init, headers });
  if (res.status === 401) {
    clearToken();
    window.location.assign("/login");
  }
  return res;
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
