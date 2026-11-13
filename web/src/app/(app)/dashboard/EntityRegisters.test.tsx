import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { jsonResponse, listEnvelope, renderWithProviders } from "@/test/renderWithProviders";
import AdminDashboard from "./AdminDashboard";

// Ported from the entity tests of frontend/src/pages/dashboards.test.tsx (S01-22): the resolution ledger and its trigger, and the merge
// review queue (four states, decisions, pagination). The registers are the reference's markup and behaviour; what changed is the link
// component and the worker hint. jsdom does no layout, so how they look is the visual parity run's.

const adminPayload = (overrides: Record<string, unknown> = {}) => ({
  role: "admin", userCounts: { student: 1, investor: 0, admin: 1 },
  corpusCounts: {
    analysisModes: [], stories: { total: 0, curated: 0, insideRecencyWindow: 0 }, assignments: { autoAccepted: 0, pendingReview: 0, unassigned: 0 },
    publishers: 0, entities: 0, entityEdges: 0, mergeProposalsOutstanding: 0, users: [], recencyWindowHours: 168,
  },
  connectors: [], ingestionRuns: [], clusteringRuns: [], entityResolutionRuns: [], promptClaimCountRange: { min: 2, max: 8 }, promptTemplates: [],
  ...overrides,
});
const publisherPage = { page: 1, pageSize: 20, total: 0, totalPages: 1, corpusWidestArticleCount: 0, q: "", items: [] };

// Candidate pairs are same-kind, so one `kind`; the survivor is the more-reported side, fixed by the pass rather than chosen here.
const mergeProposal = (overrides: Record<string, unknown> = {}) => ({
  id: "mp1", similarity: 0.78, kind: "organization",
  survivor: {
    id: "e1", kind: "organization", canonicalName: "Australian Associated Press", articleCount: 9,
    // Accepted into a Story, so this one has a record a reviewer can open.
    articles: [{ id: "a2", title: "Wire service reports grid delay", url: "https://ledger.example/wire-grid", publishedAt: "2026-08-30T07:00:00.000Z", story: { id: "s1", slug: "grid-delay", title: "Grid delay" } }],
  },
  merged: {
    id: "e2", kind: "organization", canonicalName: "Australian Associated", articleCount: 3,
    // Firehose reporting in no Story: the majority case the graph reads.
    articles: [{ id: "a3", title: "Truncated byline on interconnector filing", url: "https://ledger.example/byline", publishedAt: "2026-08-29T07:00:00.000Z", story: null }],
  },
  ...overrides,
});

// Writes answer `command`; `proposals` null leaves the merge queue loading. Every other read answers an empty queue or the console payload.
function mockConsole({ payload = adminPayload(), proposals = [] as Record<string, unknown>[] | null, command = jsonResponse({ status: "accepted" }, 202) } = {}) {
  vi.mocked(fetch).mockImplementation((input, init) => {
    const url = String(input);
    const method = (init as RequestInit | undefined)?.method;
    if (method && method !== "GET") return Promise.resolve(command);
    if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
    if (url.startsWith("/api/v1/graph/merge-proposals")) {
      return proposals === null ? new Promise<Response>(() => {}) : Promise.resolve(jsonResponse({ ...listEnvelope(proposals), retainedDays: 7 }));
    }
    if (url.startsWith("/api/v1/clustering/pending") || url.startsWith("/api/v1/stories")) return Promise.resolve(jsonResponse(listEnvelope([])));
    return Promise.resolve(jsonResponse(payload));
  });
}
const callTo = (path: string) => vi.mocked(fetch).mock.calls.find(([input]) => String(input) === path);

describe("Entity resolution runs register", () => {
  it("distinguishes 'resolution has not run yet' from a broken register", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    const runs = await screen.findByRole("region", { name: "Entity resolution runs" });
    expect(within(runs).getByText(/Entity resolution has not run yet/)).toBeInTheDocument();
  });

  it("registers an EntityResolutionRun with the counts an operator reads it for", async () => {
    mockConsole({
      payload: adminPayload({
        entityResolutionRuns: [{
          id: "g1", status: "succeeded", startedAt: "2026-08-31T10:20:00.000Z", completedAt: "2026-08-31T10:20:30.000Z",
          annotationsRead: 19442, articlesRead: 968, considered: 40, promoted: 12, belowFloor: 28, demoted: 3, merged: 2, proposed: 5, edgesBuilt: 57, errorSummary: null,
        }],
      }),
    });
    renderWithProviders(<AdminDashboard />);
    const runs = await screen.findByRole("region", { name: "Entity resolution runs" });
    const row = within(runs).getByRole("listitem");
    // considered 40 = promoted 12 + below floor 28: the floor is the whole decision this pass makes.
    expect(within(row).getByText("Considered").closest("div")).toHaveTextContent("40");
    expect(within(row).getByText("Promoted").closest("div")).toHaveTextContent("12");
    expect(within(row).getByText("Below floor").closest("div")).toHaveTextContent("28");
    expect(within(row).getByText("Annotations").closest("div")).toHaveTextContent("19442");
    expect(within(row).getByText("Articles").closest("div")).toHaveTextContent("968");
    expect(within(row).getByText("Demoted").closest("div")).toHaveTextContent("3");
    expect(within(row).getByText("Edges").closest("div")).toHaveTextContent("57");
    // Pairs, not names, so both sit outside the sum.
    expect(within(row).getByText("Merged").closest("div")).toHaveTextContent("2");
    expect(within(row).getByText("Proposed").closest("div")).toHaveTextContent("5");
  });

  it("queues the resolution pass and says so, rather than claiming it resolved", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: "Run resolution" }));
    expect(callTo("/api/v1/graph/resolution-runs")?.[1]).toMatchObject({ method: "POST" });
    const runs = screen.getByRole("region", { name: "Entity resolution runs" });
    expect(await within(runs).findByRole("status")).toHaveTextContent("Entity resolution queued");
    expect(within(runs).getByRole("status")).toHaveTextContent("uv run tessera graph-worker");
    // The worker is what promotes and connects, so the ledger below is still empty.
    expect(within(runs).getByText(/Entity resolution has not run yet/)).toBeInTheDocument();
  });

  it("states a refused trigger in the register where it happened", async () => {
    mockConsole({ command: jsonResponse({ error: "Redis unavailable" }, 500) });
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: "Run resolution" }));
    const runs = screen.getByRole("region", { name: "Entity resolution runs" });
    expect(await within(runs).findByRole("alert")).toHaveTextContent("Redis unavailable");
  });
});

describe("Entity merge review register", () => {
  it("states that the merge queue is loading while the rest of the console is not", async () => {
    mockConsole({ proposals: null });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    expect(within(review).getByRole("status")).toHaveTextContent(/Loading the candidate merges/);
    expect(screen.getByRole("region", { name: "Publishers" })).toBeInTheDocument();
  });

  it("offers a retry when the merge queue alone cannot be loaded", async () => {
    vi.mocked(fetch).mockImplementation((input) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
      if (url.startsWith("/api/v1/graph/merge-proposals")) return Promise.resolve(jsonResponse({ error: "Merge queue unavailable" }, 500));
      if (url.startsWith("/api/v1/clustering/pending") || url.startsWith("/api/v1/stories")) return Promise.resolve(jsonResponse(listEnvelope([])));
      return Promise.resolve(jsonResponse(adminPayload()));
    });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    expect(await within(review).findByRole("alert")).toHaveTextContent("Merge queue unavailable");
    expect(within(review).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("distinguishes an empty merge queue from a broken one", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    expect(await within(review).findByText(/No candidate merge is waiting on a decision/)).toBeInTheDocument();
  });

  it("registers a candidate merge with both names, their kind, and the reporting behind each", async () => {
    mockConsole({ proposals: [mergeProposal()] });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    // Which name survives is the pass's decision, so the row states the fold rather than offering an orientation to choose.
    expect(await within(review).findByText("Fold “Australian Associated” into “Australian Associated Press”")).toBeInTheDocument();
    expect(within(review).getByText("Similarity").closest("div")).toHaveTextContent("0.78");
    expect(within(review).getByText("Kind").closest("div")).toHaveTextContent("organization");
    expect(within(review).getByText("Kept · Australian Associated Press · 9 Articles")).toBeInTheDocument();
    expect(within(review).getByText("Folded in · Australian Associated · 3 Articles")).toBeInTheDocument();
    // Each sample opens where it can be read: an Article a Story accepted has a record, and the rest opens at its Publisher.
    expect(within(review).getByRole("link", { name: "Wire service reports grid delay" })).toHaveAttribute("href", "/articles/a2");
    expect(within(review).getByRole("link", { name: /Truncated byline/ })).toHaveAttribute("href", "https://ledger.example/byline");
    expect(within(review).getByRole("link", { name: /Truncated byline/ })).toHaveAttribute("target", "_blank");
    // The price of AGENTS.md's exemption: a queue reading the firehose says which corpus it read.
    expect(within(review).getByText("Corpus").closest("div")).toHaveTextContent("GDELT firehose, plus Tessera’s Curated Corpus");
    expect(within(review).getByText("Retention window").closest("div")).toHaveTextContent("Rolling 7 days");
  });

  it("says a name has no kept edge to sample rather than showing an empty list", async () => {
    mockConsole({ proposals: [mergeProposal({ merged: { ...mergeProposal().merged, articles: [] } })] });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    expect(await within(review).findByText(/No kept edge behind this name/)).toBeInTheDocument();
  });

  it.each([["Accept", "accept"], ["Refuse", "refuse"]])("sends the %s decision for the candidate merge it sits beside", async (label, decision) => {
    mockConsole({ proposals: [mergeProposal()], command: jsonResponse({ proposalId: "mp1", decision, survivorEntityId: "e1", mergedEntityId: "e2" }) });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    await userEvent.click(await within(review).findByRole("button", { name: label }));
    expect(callTo("/api/v1/graph/merge-proposals/mp1")?.[1]).toMatchObject({ method: "PATCH", body: JSON.stringify({ decision }) });
  });

  it("states a decision another operator already made in the merge register alone", async () => {
    mockConsole({ proposals: [mergeProposal()], command: jsonResponse({ error: "Merge proposal not found" }, 404) });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    await userEvent.click(await within(review).findByRole("button", { name: "Refuse" }));
    expect(await within(review).findByRole("alert")).toHaveTextContent("Merge proposal not found");
    expect(screen.getByRole("region", { name: "Publishers" })).toBeInTheDocument();
  });

  it("turns the page when the merge queue is longer than one page, refetching it", async () => {
    vi.mocked(fetch).mockImplementation((input) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
      if (url.startsWith("/api/v1/graph/merge-proposals?page=2")) {
        return Promise.resolve(jsonResponse({ ...listEnvelope([mergeProposal({ id: "mp11" })], { page: 2, total: 11, totalPages: 2 }), retainedDays: 7 }));
      }
      if (url.startsWith("/api/v1/graph/merge-proposals")) {
        return Promise.resolve(jsonResponse({ ...listEnvelope(Array.from({ length: 10 }, (_, i) => mergeProposal({ id: `mp${i + 1}` })), { total: 11, totalPages: 2 }), retainedDays: 7 }));
      }
      if (url.startsWith("/api/v1/clustering/pending") || url.startsWith("/api/v1/stories")) return Promise.resolve(jsonResponse(listEnvelope([])));
      return Promise.resolve(jsonResponse(adminPayload()));
    });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Entity merge review" });
    expect(await within(review).findByText("11 awaiting a decision")).toBeInTheDocument();
    expect(await within(review).findByText("Entries 1–10 of 11 · Page 1 of 2")).toBeInTheDocument();
    await userEvent.click(within(review).getByRole("button", { name: "Next" }));
    expect(await within(review).findByText("Entries 11–11 of 11 · Page 2 of 2")).toBeInTheDocument();
    expect(callTo("/api/v1/graph/merge-proposals?page=2")).toBeDefined();
  });
});
