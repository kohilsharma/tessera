// First, so the next/navigation stub is registered before the page imports it.
import { renderWithNavigation } from "@/test/navigation";
import { describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { jsonResponse } from "@/test/renderWithProviders";
import RoleDashboard from "./page";

const me = (role: string) => jsonResponse({ id: "u1", email: `${role}@tessera.local`, role });
const render = (route: string) => renderWithNavigation(<RoleDashboard />, { route, path: "/dashboard/:role" });

describe("Role dashboard routing", () => {
  // Both article paths: the refusal names the caller's role, and "a investor" would be the first thing a reader notices.
  it.each([
    ["student", "Your account is a student, so that dashboard is not yours."],
    ["investor", "Your account is an investor, so that dashboard is not yours."],
  ])("refuses a dashboard that is not the caller's, in the error treatment (%s)", async (role, message) => {
    vi.mocked(fetch).mockResolvedValue(me(role));

    render("/dashboard/admin");

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.getByRole("link", { name: "Go to your dashboard" })).toHaveAttribute("href", "/dashboard");
    // The refusal is decided before the other role's endpoint is asked: the only request is who the caller is.
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url))).toEqual(["/api/v1/auth/me"]);
  });

  it("refuses a role the app has no dashboard for", async () => {
    vi.mocked(fetch).mockResolvedValue(me("admin"));

    render("/dashboard/owner");

    expect(await screen.findByRole("alert")).toHaveTextContent("Your account is an admin, so that dashboard is not yours.");
  });

  it("shows a Student their own desk", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith("/auth/me")
        ? me("student")
        : jsonResponse({ role: "student", studyCollections: [], flashcards: { dueCount: 0, totalCount: 0, nextDueAt: null } }),
    );

    render("/dashboard/student");

    expect(await screen.findByRole("heading", { level: 1, name: "Your desk" })).toBeInTheDocument();
  });

  it("opens the Investor dashboard for an Investor", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/dashboard/investor")
        ? jsonResponse({ role: "investor", watchlist: [], watchlistTotal: 0, sectors: [], comparableStories: [] })
        : me("investor"),
    );

    render("/dashboard/investor");

    expect(await screen.findByRole("heading", { level: 1, name: "Watchlist" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 2, name: "Your watchlist" })).toBeInTheDocument();
  });
});
