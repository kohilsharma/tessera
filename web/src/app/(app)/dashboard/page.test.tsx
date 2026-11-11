// First, so the next/navigation stub is registered before the page imports it.
import { nav, renderWithNavigation } from "@/test/navigation";
import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { jsonResponse } from "@/test/renderWithProviders";
import DashboardRedirect from "./page";

describe("/dashboard", () => {
  it.each(["student", "investor", "admin"])("sends a %s to their own dashboard", async (role) => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ id: "u1", email: `${role}@tessera.local`, role }));

    renderWithNavigation(<DashboardRedirect />, { route: "/dashboard", path: "/dashboard" });

    await waitFor(() => expect(nav.pathname).toBe(`/dashboard/${role}`));
  });

  it("states a failed lookup with a way to retry, and does not redirect", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Database unreachable" }, 500));

    renderWithNavigation(<DashboardRedirect />, { route: "/dashboard", path: "/dashboard" });

    expect(await screen.findByRole("alert")).toHaveTextContent("Database unreachable");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(nav.pathname).toBe("/dashboard");
  });
});
