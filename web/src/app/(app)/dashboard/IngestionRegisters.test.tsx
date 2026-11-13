import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import AdminDashboard from "./AdminDashboard";

// Ported from the connector and run tests of frontend/src/pages/dashboards.test.tsx (S01-19). The registers are the reference's
// markup and behaviour; what changed is the link component, the worker hint and the schedule sentence. jsdom does no layout, so
// how they look is the visual parity run's.

const connector = { id: "c1", name: "GDELT GKG", kind: "gdelt_gkg", endpoint: "http://data.gdeltproject.org/gdeltv2/lastupdate.txt", feedProvidesFullText: null, enabled: true };
const ingestionRun = (overrides: Record<string, unknown> = {}) => ({
  id: "r1", connectorId: "c1", connectorName: "GDELT GKG", status: "succeeded", startedAt: "2026-08-30T10:00:00.000Z",
  completedAt: "2026-08-30T10:00:02.000Z", discovered: 6, inserted: 2, enriched: 3, duplicate: 1, rejectedByPolicy: 0, failed: 0,
  errorSummary: null, articlesLinked: true, ...overrides,
});
const adminPayload = (overrides: Record<string, unknown> = {}) => ({
  role: "admin", userCounts: { student: 1, investor: 0, admin: 1 },
  corpusCounts: {
    analysisModes: [], stories: { total: 0, curated: 0, insideRecencyWindow: 0 }, assignments: { autoAccepted: 0, pendingReview: 0, unassigned: 0 },
    publishers: 0, entities: 0, entityEdges: 0, mergeProposalsOutstanding: 0, users: [], recencyWindowHours: 168,
  },
  connectors: [connector], ingestionRuns: [], clusteringRuns: [], entityResolutionRuns: [], promptClaimCountRange: { min: 2, max: 8 }, promptTemplates: [],
  ...overrides,
});
const reviewQueue = { page: 1, pageSize: 20, total: 0, totalPages: 1, items: [] };
const mergeQueue = { ...reviewQueue, retainedDays: 7 };
const publisherPage = { page: 1, pageSize: 20, total: 0, totalPages: 1, corpusWidestArticleCount: 0, q: "", items: [] };

// `command` answers every connector command; the console payload answers everything else.
function mockConsole({ payload = adminPayload(), command }: { payload?: unknown; command?: Response } = {}) {
  vi.mocked(fetch).mockImplementation((input) => {
    const url = String(input);
    if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
    if (url.startsWith("/api/v1/clustering/pending")) return Promise.resolve(jsonResponse(reviewQueue));
    if (url.startsWith("/api/v1/graph/merge-proposals")) return Promise.resolve(jsonResponse(mergeQueue));
    if (url.startsWith("/api/v1/ingestion/") && command) return Promise.resolve(command.clone());
    return Promise.resolve(jsonResponse(payload));
  });
}
// The console still carries other tickets' placeholder notices (also role "status"), so a notice is read within its register.
const connectorsRegion = () => within(screen.getByRole("region", { name: "Ingestion connectors" }));
const callTo = (path: string) => vi.mocked(fetch).mock.calls.find(([input]) => String(input) === path);

describe("Ingestion connectors register", () => {
  it("queues a connector run and says so, rather than claiming it ran", async () => {
    mockConsole({ command: jsonResponse({ connectorId: "c1", status: "accepted" }, 202) });
    renderWithProviders(<AdminDashboard />);

    await userEvent.click(await screen.findByRole("button", { name: "Run" }));

    expect(callTo("/api/v1/ingestion/connectors/c1/run")?.[1]).toMatchObject({ method: "POST" });
    expect(await connectorsRegion().findByRole("status")).toHaveTextContent("Run queued");
    expect(connectorsRegion().getByRole("status")).toHaveTextContent("uv run tessera worker");
    expect(within(screen.getByRole("region", { name: "Ingestion runs" })).getByText(/No connector has run yet/)).toBeInTheDocument();
  });

  it("offers no Run for a disabled connector, and enables it in one press", async () => {
    const paused = { ...connector, id: "c1", name: "Paused feed", kind: "rss", endpoint: "https://paused.example/feed.xml", enabled: false };
    let connectors: Record<string, unknown>[] = [paused];
    vi.mocked(fetch).mockImplementation((input, init) => {
      if (String(input).startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
      if (String(input).startsWith("/api/v1/clustering/pending")) return Promise.resolve(jsonResponse(reviewQueue));
      if (String(input).startsWith("/api/v1/graph/merge-proposals")) return Promise.resolve(jsonResponse(mergeQueue));
      if ((init as RequestInit | undefined)?.method === "PATCH") {
        connectors = [{ ...paused, enabled: true }];
        return Promise.resolve(jsonResponse({ ...paused, enabled: true }));
      }
      return Promise.resolve(jsonResponse(adminPayload({ connectors })));
    });
    renderWithProviders(<AdminDashboard />);

    expect(await screen.findByRole("button", { name: "Run" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Enable" }));

    expect(callTo("/api/v1/ingestion/connectors/c1")?.[1]).toMatchObject({ method: "PATCH", body: JSON.stringify({ enabled: true }) });
    expect(await screen.findByRole("button", { name: "Disable" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run" })).toBeEnabled();
  });

  it("says how to get connectors when there are none", async () => {
    mockConsole({ payload: adminPayload({ connectors: [] }) });
    renderWithProviders(<AdminDashboard />);
    const region = await screen.findByRole("region", { name: "Ingestion connectors" });
    expect(within(region).getByText(/No connectors/)).toBeInTheDocument();
  });

  it("creates a connector from the register's own form, with the extraction checkbox bound to the inverse of the stored field", async () => {
    mockConsole({
      command: jsonResponse({ id: "c2", name: "Guardian world", kind: "rss", endpoint: "https://guardian.example/rss", feedProvidesFullText: true, enabled: true }, 201),
    });
    renderWithProviders(<AdminDashboard />);

    await userEvent.click(await screen.findByRole("button", { name: "Add connector" }));
    const form = screen.getByRole("form", { name: "Create connector" });
    await userEvent.type(within(form).getByLabelText("Name"), "Guardian world");
    await userEvent.type(within(form).getByLabelText("Endpoint"), "https://guardian.example/rss");
    expect(within(form).getByLabelText("Kind")).toHaveValue("rss");
    const fetchPage = within(form).getByLabelText(/Fetch the full article page/);
    expect(fetchPage).toBeChecked(); // the stored default is false, which reads as "fetch the page" on
    await userEvent.click(fetchPage);
    await userEvent.click(within(form).getByRole("button", { name: "Create connector" }));

    const call = callTo("/api/v1/ingestion/connectors");
    expect(call?.[1]).toMatchObject({ method: "POST" });
    expect(JSON.parse(String((call?.[1] as RequestInit).body))).toMatchObject({
      name: "Guardian world", kind: "rss", endpoint: "https://guardian.example/rss", feedProvidesFullText: true,
    });
    expect(await connectorsRegion().findByRole("status")).toHaveTextContent("Guardian world created.");
  });

  it("edits an existing connector through the same form, prefilled", async () => {
    mockConsole({ command: jsonResponse(connector) });
    renderWithProviders(<AdminDashboard />);

    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Edit connector" });
    expect(within(form).getByLabelText("Name")).toHaveValue("GDELT GKG");
    expect(within(form).queryByLabelText(/Fetch the full article page/)).not.toBeInTheDocument(); // the feed policy belongs to RSS alone
    await userEvent.clear(within(form).getByLabelText("Endpoint"));
    await userEvent.type(within(form).getByLabelText("Endpoint"), "http://data.gdeltproject.org/gdeltv2/moved.txt");
    await userEvent.click(within(form).getByRole("button", { name: "Save connector" }));

    const call = callTo("/api/v1/ingestion/connectors/c1");
    expect(call?.[1]).toMatchObject({ method: "PATCH" });
    expect(JSON.parse(String((call?.[1] as RequestInit).body))).toMatchObject({ endpoint: "http://data.gdeltproject.org/gdeltv2/moved.txt" });
    expect(await connectorsRegion().findByRole("status")).toHaveTextContent("GDELT GKG updated.");
  });

  it("states what a deletion will keep before it happens, and what it kept after", async () => {
    mockConsole({ command: jsonResponse({ status: "deleted", runsRetained: 3, message: "Connector deleted; 3 ingestion runs retained." }) });
    renderWithProviders(<AdminDashboard />);

    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const confirmation = await screen.findByRole("alertdialog");
    expect(callTo("/api/v1/ingestion/connectors/c1")).toBeUndefined(); // the press asks, it does not do
    expect(within(confirmation).getByRole("heading")).toHaveTextContent("Delete GDELT GKG?");
    expect(confirmation).toHaveTextContent(/run history is kept/i);
    await userEvent.click(within(confirmation).getByRole("button", { name: "Delete connector" }));

    expect(callTo("/api/v1/ingestion/connectors/c1")?.[1]).toMatchObject({ method: "DELETE" });
    expect(await connectorsRegion().findByRole("status")).toHaveTextContent("3 ingestion runs retained");
    expect(screen.getByText(/run history stays in the ledger below/i)).toBeInTheDocument();
  });

  it("deletes nothing when the operator backs out of the confirmation", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Keep it" }));
    expect(callTo("/api/v1/ingestion/connectors/c1")).toBeUndefined();
  });

  it("states a refused command in the connector register rather than blanking the console", async () => {
    mockConsole({ command: jsonResponse({ error: "Connector is disabled" }, 422) });
    renderWithProviders(<AdminDashboard />);

    await userEvent.click(await screen.findByRole("button", { name: "Run" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Connector is disabled");
    expect(screen.getByRole("region", { name: "Publishers" })).toBeInTheDocument();
  });

  it("links http(s) endpoints out and leaves the internal one as text", async () => {
    mockConsole({ payload: adminPayload({ connectors: [connector, { id: "c2", name: "Extraction pass", kind: "readability", endpoint: "internal:readability", enabled: true }] }) });
    renderWithProviders(<AdminDashboard />);

    const region = await screen.findByRole("region", { name: "Ingestion connectors" });
    const feed = within(region).getByRole("link", { name: connector.endpoint });
    expect(feed).toHaveAttribute("target", "_blank");
    expect(feed).toHaveAttribute("rel", "noopener noreferrer");
    expect(within(region).queryByRole("link", { name: "internal:readability" })).toBeNull();
    expect(within(region).getByText("internal:readability")).toBeInTheDocument();
  });
});

describe("Ingestion runs register", () => {
  it("distinguishes 'nothing has run yet' from a broken panel", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    expect(within(await screen.findByRole("region", { name: "Ingestion runs" })).getByText(/No connector has run yet/)).toBeInTheDocument();
  });

  it("registers each run with its counters, in the order the API returns, and shows why a failed one failed", async () => {
    mockConsole({
      payload: adminPayload({
        ingestionRuns: [
          ingestionRun(),
          ingestionRun({ id: "r0", status: "failed", discovered: 0, inserted: 0, enriched: 0, duplicate: 0, errorSummary: "getaddrinfo ENOTFOUND feed.invalid" }),
        ],
      }),
    });
    renderWithProviders(<AdminDashboard />);

    const runs = await screen.findByRole("region", { name: "Ingestion runs" });
    const [newest, older] = within(runs).getAllByRole("listitem");
    expect(within(newest).getByText("Succeeded")).toBeInTheDocument();
    expect(within(newest).getByText("Discovered").closest("div")).toHaveTextContent("6");
    expect(within(newest).getByText("Inserted").closest("div")).toHaveTextContent("2");
    expect(within(newest).getByText("Enriched").closest("div")).toHaveTextContent("3");
    expect(within(newest).getByText("Duplicate").closest("div")).toHaveTextContent("1");
    expect(within(older).getByText("Status").closest("div")).toHaveTextContent("Failed");
    expect(within(older).getByText(/ENOTFOUND feed.invalid/)).toBeInTheDocument();
  });

  it("links a run's inserted and enriched counts to its page, and states unattributable runs", async () => {
    mockConsole({ payload: adminPayload({ ingestionRuns: [ingestionRun(), ingestionRun({ id: "r0", articlesLinked: false, inserted: 4, enriched: 2 })] }) });
    renderWithProviders(<AdminDashboard />);

    const runs = await screen.findByRole("region", { name: "Ingestion runs" });
    const [linked, old] = within(runs).getAllByRole("listitem");
    expect(within(linked).getByRole("link", { name: "2" })).toHaveAttribute("href", "/admin/ingestion-runs/r1?kind=inserted");
    expect(within(linked).getByRole("link", { name: "3" })).toHaveAttribute("href", "/admin/ingestion-runs/r1?kind=enriched");
    expect(within(old).queryByRole("link")).toBeNull();
    expect(within(old).getByText(/articles unattributable/)).toBeInTheDocument();
  });
});
