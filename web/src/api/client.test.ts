import { describe, expect, it, vi } from "vitest";
import { ApiError, NO_LOCAL_ACCOUNT, authFetch, getHealth, getJson, getJsonOrNull, sendJson, toQueryString } from "@/api/client";
import { readRoleHint, writeRoleHint } from "@/lib/session";
import { jsonResponse } from "@/test/renderWithProviders";

// window.Clerk as ClerkProvider leaves it once loaded.
function stubClerk(token: string | null) {
  const signOut = vi.fn(async () => {});
  vi.stubGlobal("Clerk", { loaded: true, session: token ? { getToken: async () => token } : null, signOut });
  return { signOut };
}

describe("the fetch layer", () => {
  it("getHealth reads the same-origin /api/v1/health", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ status: "ok", db: "ok", timestamp: "2026-11-07T00:00:00.000Z" }));
    await expect(getHealth()).resolves.toMatchObject({ status: "ok" });
    expect(fetch).toHaveBeenCalledWith("/api/v1/health");
  });

  it("getHealth throws the body's {error}, or a status message when the body is unreadable", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ error: "database down" }, 500));
    await expect(getHealth()).rejects.toThrow("database down");
    vi.mocked(fetch).mockResolvedValueOnce({ ok: false, status: 502, json: async () => { throw new Error("html"); } } as unknown as Response);
    await expect(getHealth()).rejects.toThrow("Health check failed: 502");
  });

  it("maps a failed read to an ApiError carrying the status and the house {error} text", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Not allowed" }, 403));
    const error = await getJson("/api/v1/x", "Could not load x").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ name: "ApiError", message: "Not allowed", status: 403 });
  });

  it("falls back to the caller's message when the body has no string error", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: 5 }, 500));
    await expect(getJson("/api/v1/x", "Could not load x")).rejects.toThrow("Could not load x");
  });

  it("getJsonOrNull answers null for 404 only", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({}, 404));
    await expect(getJsonOrNull("/api/v1/x", "m")).resolves.toBeNull();
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ error: "boom" }, 500));
    await expect(getJsonOrNull("/api/v1/x", "m")).rejects.toMatchObject({ status: 500 });
  });

  it("sendJson sends a JSON body, none for undefined, and answers undefined for 204", async () => {
    vi.mocked(fetch).mockResolvedValueOnce({ ok: true, status: 204 } as Response);
    await expect(sendJson("DELETE", "/api/v1/x/1", undefined, "m")).resolves.toBeUndefined();
    const init = vi.mocked(fetch).mock.calls[0][1]!;
    expect(init.body).toBeUndefined();

    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ id: 1 }));
    await sendJson("POST", "/api/v1/x", { a: 1 }, "m");
    const post = vi.mocked(fetch).mock.calls[1][1]!;
    expect(post.body).toBe('{"a":1}');
    expect(new Headers(post.headers).get("Content-Type")).toBe("application/json");
  });

  it("attaches the Clerk session token as a bearer header", async () => {
    stubClerk("tok");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({}));
    await authFetch("/api/v1/auth/me", { headers: { "X-Test": "1" } });
    const headers = new Headers(vi.mocked(fetch).mock.calls[0][1]!.headers);
    expect(headers.get("Authorization")).toBe("Bearer tok");
    expect(headers.get("X-Test")).toBe("1");
  });

  it("sends no Authorization header when signed out", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({}));
    await authFetch("/api/v1/health");
    expect(new Headers(vi.mocked(fetch).mock.calls[0][1]!.headers).has("Authorization")).toBe(false);
  });

  it("on a 401 ends the Clerk session, drops the role hint and goes to /login", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, pathname: "/stories" });
    const { signOut } = stubClerk("tok");
    writeRoleHint("student");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Invalid or expired token" }, 401));
    await authFetch("/api/v1/auth/me");
    expect(signOut).toHaveBeenCalled();
    expect(readRoleHint()).toBeNull();
    expect(assign).toHaveBeenCalledWith("/login");
  });

  it("sends a signed-in visitor with no local account to finish registering, keeping the session", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, pathname: "/dashboard" });
    const { signOut } = stubClerk("tok");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: NO_LOCAL_ACCOUNT }, 401));
    await authFetch("/api/v1/auth/me");
    expect(assign).toHaveBeenCalledWith("/register");
    expect(signOut).not.toHaveBeenCalled();
  });

  it("does not redirect to the page it is already on", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, pathname: "/register" });
    stubClerk("tok");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: NO_LOCAL_ACCOUNT }, 401));
    await authFetch("/api/v1/auth/me");
    expect(assign).not.toHaveBeenCalled();
  });

  it("serialises query params, skipping undefined", () => {
    expect(toQueryString({ page: 2, q: undefined, sort: "asc" })).toBe("?page=2&sort=asc");
    expect(toQueryString({})).toBe("");
  });
});
