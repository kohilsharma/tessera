import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AdminIngestionRun from "./AdminIngestionRun";
import { jsonResponse, renderWithProviders } from "../test/renderWithProviders";

// The run drill-down (chapter 07 item 4): the page a console count lands on. Its
// content contract is the chapter's rule — the rows shown are the rows the count
// counted — plus the two honest empties (a run that did nothing, and a run whose
// articles are unattributable because it predates the linkage) and the
// membership label that decides where a row can be read.

const run = {
  id: "r1",
  connectorId: "c1",
  connectorName: "GDELT GKG",
  status: "succeeded",
  startedAt: "2026-08-30T10:00:00.000Z",
  completedAt: "2026-08-30T10:00:02.000Z",
  discovered: 6,
  inserted: 2,
  enriched: 1,
  duplicate: 3,
  rejectedByPolicy: 0,
  failed: 0,
  errorSummary: null,
};

const article = (overrides: Record<string, unknown> = {}) => ({
  id: "a1",
  title: "Wire service reports grid delay",
  url: "https://ledger.example/wire-grid",
  publishedAt: "2026-08-30T07:00:00.000Z",
  analysisTextMode: "metadata_only",
  publisher: { id: "p1", name: "The Ledger" },
  story: null,
  ...overrides,
});

const payload = (overrides: Record<string, unknown> = {}) => ({
  run,
  kind: "inserted",
  items: [
    article(),
    // An accepted member: the label says so, and the row opens its record.
    article({ id: "a2", title: "Operator confirms new date", story: { id: "s1", slug: "grid", title: "Grid delay" } }),
  ],
  page: 1,
  pageSize: 20,
  total: 2,
  totalPages: 1,
  ...overrides,
});

function mockRun(overrides: Record<string, unknown> = payload()) {
  vi.mocked(fetch).mockImplementation((input) => {
    const url = String(input);
    const kind = url.includes("kind=enriched") ? "enriched" : "inserted";
    return Promise.resolve(jsonResponse({ ...overrides, kind }));
  });
}

describe("AdminIngestionRun", () => {
  it("lists the run's articles, opening records only where membership allows", async () => {
    mockRun();

    renderWithProviders(<AdminIngestionRun />, {
      route: "/admin/ingestion-runs/r1?kind=inserted",
      path: "/admin/ingestion-runs/:runId",
    });

    // The header states the run and the counter the page is answerable to.
    expect(await screen.findByText(/GDELT GKG · .+ · Inserted 2/)).toBeInTheDocument();

    const record = await screen.findByRole("link", { name: "Operator confirms new date" });
    expect(record).toHaveAttribute("href", "/articles/a2");
    // A firehose row has no record: the original at its publisher is the only
    // place to read it, and it opens there in a new tab.
    const original = screen.getByRole("link", { name: "Wire service reports grid delay" });
    expect(original).toHaveAttribute("href", "https://ledger.example/wire-grid");
    expect(original).toHaveAttribute("target", "_blank");
    // The label, stated beside the row it belongs to.
    expect(within(record.closest("li")!).getByText("Grid delay")).toBeInTheDocument();
  });

  it("switches between the inserted and enriched readings", async () => {
    mockRun();

    renderWithProviders(<AdminIngestionRun />, {
      route: "/admin/ingestion-runs/r1?kind=inserted",
      path: "/admin/ingestion-runs/:runId",
    });
    await screen.findByRole("link", { name: "Operator confirms new date" });

    await userEvent.click(screen.getByRole("link", { name: "Enriched" }));

    expect(await screen.findByText(/Enriched 1/)).toBeInTheDocument();
    expect(
      vi.mocked(fetch).mock.calls.find(([input]) => String(input).includes("kind=enriched")),
    ).toBeDefined();
  });

  it("states unattributable articles rather than showing a wrong list", async () => {
    mockRun(payload({ items: [], total: 0 }));

    renderWithProviders(<AdminIngestionRun />, {
      route: "/admin/ingestion-runs/r1?kind=inserted",
      path: "/admin/ingestion-runs/:runId",
    });

    expect(await screen.findByText(/articles are unattributable/i)).toBeInTheDocument();
    expect(screen.queryByRole("listitem")).toBeNull();
  });

  it("says when a run simply did nothing, which is a different empty", async () => {
    mockRun(payload({ items: [], total: 0, run: { ...run, inserted: 0 } }));

    renderWithProviders(<AdminIngestionRun />, {
      route: "/admin/ingestion-runs/r1?kind=inserted",
      path: "/admin/ingestion-runs/:runId",
    });

    expect(await screen.findByText(/This run inserted nothing/i)).toBeInTheDocument();
  });

  it("states how many counted rows survive retention when the list is shorter than the count", async () => {
    // A partial survival (0 < total < count) is the retention note: GDELT's
    // firehose rows are pruned on a rolling window, so an old run can hold
    // fewer rows than it counted.
    mockRun(payload({ total: 5, run: { ...run, inserted: 12 } }));

    renderWithProviders(<AdminIngestionRun />, {
      route: "/admin/ingestion-runs/r1?kind=inserted",
      path: "/admin/ingestion-runs/:runId",
    });

    expect(await screen.findByText(/5 still held, the rest left with retention/)).toBeInTheDocument();
  });
});
