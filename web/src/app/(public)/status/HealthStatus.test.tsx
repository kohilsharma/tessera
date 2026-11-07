import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import HealthStatus from "./HealthStatus";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

// /status and its UI states. A health read has no list to be empty, so the page's own
// states are pending, data (healthy and degraded) and error; the empty treatment is
// covered where it lives, in components/uiStates.test.tsx.

describe("System status", () => {
  it("states what it is, and what the API and database are doing, in words", async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ status: "ok", db: "ok", timestamp: "2026-08-29T19:15:28.532Z" }),
    );

    renderWithProviders(<HealthStatus />);

    expect(await screen.findByRole("heading", { level: 1, name: "System status" })).toBeInTheDocument();
    expect(screen.getByText("Responding")).toBeInTheDocument();
    expect(screen.getByText("Connected")).toBeInTheDocument();
    // The raw instant stays in the machine-readable attribute; the reader gets
    // their own locale's rendering of it, not an ISO string.
    expect(screen.getByText(/2026/)).toHaveAttribute("datetime", "2026-08-29T19:15:28.532Z");
    expect(fetch).toHaveBeenCalledWith("/api/v1/health");
  });

  it("says so in words when the answer is not ok", async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ status: "error", db: "error", timestamp: "2026-08-29T19:15:28.532Z" }),
    );

    renderWithProviders(<HealthStatus />);

    expect(await screen.findByText("Not responding")).toBeInTheDocument();
    expect(screen.getByText("Unreachable")).toBeInTheDocument();
  });

  it("announces pending as a status while the request is in flight", () => {
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<HealthStatus />);

    expect(screen.getByRole("status")).toHaveTextContent("Checking system status…");
    expect(screen.queryByRole("heading", { name: "System status" })).not.toBeInTheDocument();
  });

  it("announces a failed request as an alert, and Retry asks again", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ error: "Internal server error" }, 500))
      .mockResolvedValueOnce(jsonResponse({ status: "ok", db: "ok", timestamp: "2026-08-29T19:15:28.532Z" }));

    renderWithProviders(<HealthStatus />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("System status unavailable: Internal server error");

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Responding")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("reports a network failure as an error, not as an empty page", async () => {
    vi.mocked(fetch).mockRejectedValue(new TypeError("fetch failed"));

    renderWithProviders(<HealthStatus />);

    expect(await screen.findByRole("alert")).toHaveTextContent("System status unavailable: fetch failed");
  });
});
