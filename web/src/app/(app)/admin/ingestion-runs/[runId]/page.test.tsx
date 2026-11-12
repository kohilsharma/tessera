import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AdminIngestionRunPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

// Ported from frontend/src/pages/AdminIngestionRun.test.tsx (S01-19): the page a console count lands on. Its content contract is
// that the rows shown are the rows the count counted, plus the two honest empties and the membership label that decides where a
// row can be read.
const router = { push: vi.fn(), replace: vi.fn() };
let search = "kind=inserted";
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/admin/ingestion-runs/r1",
  useSearchParams: () => new URLSearchParams(search),
  useParams: () => ({ runId: "r1" }),
}));

const run = {
  id: "r1", connectorId: "c1", connectorName: "GDELT GKG", status: "succeeded", startedAt: "2026-08-30T10:00:00.000Z",
  completedAt: "2026-08-30T10:00:02.000Z", discovered: 6, inserted: 2, enriched: 1, duplicate: 3, rejectedByPolicy: 0, failed: 0, errorSummary: null,
};
const article = (overrides: Record<string, unknown> = {}) => ({
  id: "a1", title: "Wire service reports grid delay", url: "https://ledger.example/wire-grid", publishedAt: "2026-08-30T07:00:00.000Z",
  analysisTextMode: "metadata_only", publisher: { id: "p1", name: "The Ledger" }, story: null, ...overrides,
});
const payload = (overrides: Record<string, unknown> = {}) => ({
  run, kind: "inserted",
  items: [article(), article({ id: "a2", title: "Operator confirms new date", story: { id: "s1", slug: "grid", title: "Grid delay" } })],
  page: 1, pageSize: 20, total: 2, totalPages: 1, ...overrides,
});
function mockRun(body: Record<string, unknown> = payload()) {
  vi.mocked(fetch).mockImplementation((input) => Promise.resolve(jsonResponse({ ...body, kind: String(input).includes("kind=enriched") ? "enriched" : "inserted" })));
}

beforeEach(() => {
  vi.clearAllMocks();
  search = "kind=inserted";
});

describe("Admin ingestion run", () => {
  it("lists the run's articles, opening records only where membership allows", async () => {
    mockRun();
    renderWithProviders(<AdminIngestionRunPage />);

    expect(await screen.findByText(/GDELT GKG · .+ · Inserted 2/)).toBeInTheDocument();
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe("/api/v1/ingestion/runs/r1/articles?kind=inserted&page=1");
    const record = await screen.findByRole("link", { name: "Operator confirms new date" });
    expect(record).toHaveAttribute("href", "/articles/a2");
    const original = screen.getByRole("link", { name: "Wire service reports grid delay" });
    expect(original).toHaveAttribute("href", "https://ledger.example/wire-grid");
    expect(original).toHaveAttribute("target", "_blank");
    expect(within(record.closest("li")!).getByText("Grid delay")).toBeInTheDocument();
  });

  it("offers the inserted and enriched readings as links, and reads the kind from the address", async () => {
    search = "kind=enriched";
    mockRun();
    renderWithProviders(<AdminIngestionRunPage />);

    expect(await screen.findByText(/Enriched 1/)).toBeInTheDocument();
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toContain("kind=enriched");
    expect(screen.getByRole("link", { name: "Enriched" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Inserted" })).toHaveAttribute("href", "?kind=inserted");
  });

  it("turns the page through the address bar", async () => {
    search = "kind=inserted&page=2";
    mockRun(payload({ page: 2, total: 22, totalPages: 2 }));
    renderWithProviders(<AdminIngestionRunPage />);

    await userEvent.click(await screen.findByRole("button", { name: "Previous" }));
    expect(router.push).toHaveBeenCalledWith("/admin/ingestion-runs/r1?kind=inserted&page=1");
  });

  it("states unattributable articles rather than showing a wrong list", async () => {
    mockRun(payload({ items: [], total: 0 }));
    renderWithProviders(<AdminIngestionRunPage />);
    expect(await screen.findByText(/articles are unattributable/i)).toBeInTheDocument();
    expect(screen.queryByRole("listitem")).toBeNull();
  });

  it("says when a run simply did nothing, which is a different empty", async () => {
    mockRun(payload({ items: [], total: 0, run: { ...run, inserted: 0 } }));
    renderWithProviders(<AdminIngestionRunPage />);
    expect(await screen.findByText(/This run inserted nothing/i)).toBeInTheDocument();
  });

  it("states how many counted rows survive retention when the list is shorter than the count", async () => {
    mockRun(payload({ total: 5, run: { ...run, inserted: 12 } }));
    renderWithProviders(<AdminIngestionRunPage />);
    expect(await screen.findByText(/5 still held, the rest left with retention/)).toBeInTheDocument();
  });

  it("offers a retry when the run cannot be loaded", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Ingestion run not found" }, 404));
    renderWithProviders(<AdminIngestionRunPage />);
    expect(await screen.findByText(/Could not load this run's articles: Ingestion run not found/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });
});
