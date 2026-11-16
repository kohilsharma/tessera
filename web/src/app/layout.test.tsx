import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import RootLayout from "./layout";
import { ROLE_HINT_KEY } from "@/lib/session";
import { MODE_HINT_KEY } from "@/lib/theme";

const identity = vi.hoisted(() => ({ token: "session-token" as string | null }));
vi.mock("@clerk/nextjs/server", () => ({ auth: async () => ({ getToken: async () => identity.token }) }));
vi.mock("@clerk/nextjs", () => ({ ClerkProvider: ({ children }: { children: React.ReactNode }) => children }));
vi.mock("@/components/Providers", () => ({ default: ({ children }: { children: React.ReactNode }) => children }));

beforeEach(() => {
  identity.token = "session-token";
  localStorage.clear();
  document.documentElement.dataset.theme = "newsroom";
  vi.stubGlobal("fetch", vi.fn());
});

async function firstPaint() {
  const markup = renderToStaticMarkup(await RootLayout({ children: <p>Page</p> }));
  const script = markup.match(/<script>([\s\S]*?)<\/script>/)?.[1];
  expect(script).toBeDefined();
  new Function(script!)();
}

it("paints a fresh Investor session before hydration from the local API role and mode", async () => {
  vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ role: "investor", colorMode: "dark" })));
  await firstPaint();
  expect(document.documentElement.dataset.theme).toBe("terminal");
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(fetch).toHaveBeenCalledWith(expect.stringContaining("/api/v1/auth/me"), expect.objectContaining({
    cache: "no-store", headers: { Authorization: "Bearer session-token" },
  }));
});

it("ignores another account's stored role when signed out", async () => {
  identity.token = null;
  localStorage.setItem(ROLE_HINT_KEY, "investor");
  await firstPaint();
  expect(document.documentElement.dataset.theme).toBe("newsroom");
  expect(fetch).not.toHaveBeenCalled();
});

it("keeps the page available when the API is down", async () => {
  vi.mocked(fetch).mockRejectedValue(new Error("API unavailable"));
  await firstPaint();
  expect(document.documentElement.dataset.theme).toBe("newsroom");
});

it("preserves a returning session's palette when the server lookup fails", async () => {
  localStorage.setItem(ROLE_HINT_KEY, "investor");
  localStorage.setItem(MODE_HINT_KEY, "dark");
  vi.mocked(fetch).mockRejectedValue(new Error("API unavailable"));
  await firstPaint();
  expect(document.documentElement.dataset.theme).toBe("terminal");
  expect(document.documentElement.classList.contains("dark")).toBe(true);
});

it("uses the new session's palette instead of stale browser hints", async () => {
  localStorage.setItem(ROLE_HINT_KEY, "investor");
  localStorage.setItem(MODE_HINT_KEY, "dark");
  vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ role: "student", colorMode: "light" })));
  await firstPaint();
  expect(document.documentElement.dataset.theme).toBe("studio");
  expect(document.documentElement.classList.contains("dark")).toBe(false);
  expect(localStorage.getItem(ROLE_HINT_KEY)).toBe("student");
});

it("paints the authenticated palette when browser storage is blocked", async () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ role: "investor", colorMode: "dark" })));
  await firstPaint();
  expect(document.documentElement.dataset.theme).toBe("terminal");
});
