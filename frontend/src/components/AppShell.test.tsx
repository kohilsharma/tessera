import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import AppShell from "./AppShell";
import { getToken, setToken } from "../auth/token";
import { jsonResponse } from "../test/renderWithProviders";

function renderShell(route = "/stories") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/stories" element={<p>Stories page</p>} />
            <Route path="/search" element={<p>Search page</p>} />
          </Route>
          <Route path="/login" element={<p>Login page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

// The bar the plan draws: the exact link set per role, so a link added to one
// role by accident fails here rather than shipping.
const LINKS_BY_ROLE = {
  student: ["Stories", "Articles", "Search", "Graph", "My Briefs", "Flashcards"],
  investor: ["Stories", "Articles", "Search", "Graph", "My Briefs", "Watchlist"],
  admin: ["Stories", "Articles", "Search", "Graph", "Admin"],
} as const;

function navLabels() {
  const nav = screen.getByRole("navigation", { name: "Primary navigation" });
  return within(nav)
    .getAllByRole("link")
    .map((link) => link.textContent?.replace(/\s+/g, " ").trim());
}

describe("AppShell", () => {
  it("renders primary nav marking the current route, without waiting on /auth/me", () => {
    setToken("a.jwt.token");
    vi.mocked(fetch).mockReturnValue(new Promise(() => {})); // /auth/me never resolves

    renderShell("/stories");

    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    expect(within(nav).getByRole("link", { name: "Stories" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Search" })).not.toHaveAttribute("aria-current");
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  // While the identity is still loading the bar shows the four corpus surfaces
  // every signed-in role reaches, so it never waits on the query — and never
  // shows a role's extras before it knows the role.
  it("draws the shared core while /auth/me is in flight, with no role extras", () => {
    setToken("a.jwt.token");
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

    renderShell("/stories");

    expect(navLabels()).toEqual(["Stories", "Articles", "Search", "Graph"]);
  });

  it.each(Object.entries(LINKS_BY_ROLE))("offers the %s's destinations and only those", async (role, labels) => {
    setToken("a.jwt.token");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ id: "u1", email: `${role}@tessera.local`, role }));

    renderShell("/stories");

    await screen.findByText(`${role}@tessera.local`);
    expect(navLabels()).toEqual([...labels]);
    // Timeline is nobody's destination: reachable from Search, not from the bar.
    expect(screen.queryByRole("link", { name: "Timeline" })).not.toBeInTheDocument();
    // An investor studies the market, not the material.
    if (role === "investor") expect(screen.queryByRole("link", { name: "Flashcards" })).not.toBeInTheDocument();
  });

  it("icons every destination decoratively, so the label stays the accessible name", async () => {
    setToken("a.jwt.token");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ id: "u1", email: "student@tessera.local", role: "student" }));

    renderShell("/stories");
    await screen.findByText("student@tessera.local");

    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    for (const label of LINKS_BY_ROLE.student) {
      expect(within(nav).getByRole("link", { name: label }).querySelector("svg")).toHaveAttribute(
        "aria-hidden",
        "true",
      );
    }
  });

  it("fills in the identity control once /auth/me resolves, and signs out from it", async () => {
    setToken("a.jwt.token");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ id: "u1", email: "student@tessera.local", role: "student" }));

    renderShell("/stories");

    const email = await screen.findByText("student@tessera.local");
    await userEvent.click(email);
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));

    expect(getToken()).toBeNull();
    expect(await screen.findByText("Login page")).toBeInTheDocument();
  });

  // The dashboard was reachable only through the wordmark, which nobody
  // discovers; the identity panel is where an account's destinations live.
  it("offers Dashboard, Account and Sign out from the identity panel", async () => {
    setToken("a.jwt.token");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ id: "u1", email: "student@tessera.local", role: "student" }));

    renderShell("/stories");

    await userEvent.click(await screen.findByText("student@tessera.local"));
    const panel = screen.getByText("Dashboard").closest("div");
    expect(panel).not.toBeNull();
    expect(within(panel!).getByRole("link", { name: "Dashboard" })).toHaveAttribute("href", "/dashboard");
    expect(within(panel!).getByRole("link", { name: "Account" })).toHaveAttribute("href", "/account");
    expect(within(panel!).getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("shows a retry when /auth/me fails", async () => {
    setToken("a.jwt.token");
    vi.mocked(fetch)
      .mockRejectedValueOnce(new Error("server unavailable"))
      .mockResolvedValueOnce(jsonResponse({ id: "u1", email: "student@tessera.local", role: "student" }));

    renderShell("/stories");

    expect(await screen.findByRole("alert")).toHaveTextContent("Identity unavailable");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("student@tessera.local")).toBeInTheDocument();
  });
});
