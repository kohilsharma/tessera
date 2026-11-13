import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { jsonResponse, listEnvelope, renderWithProviders } from "@/test/renderWithProviders";
import AdminDashboard from "./AdminDashboard";

// Ported from the clustering tests of frontend/src/pages/dashboards.test.tsx (S01-21): the runs ledger, the review queue (four
// states, decisions, pagination) and the Story merge form. The registers are the reference's markup and behaviour; what changed is
// the link component and the worker hint. jsdom does no layout, so how they look is the visual parity run's.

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
const pendingAssignment = (overrides: Record<string, unknown> = {}) => ({
  id: "a1", title: "Grid operator revises connection timetable", url: "https://ledger.example/timetable", publishedAt: "2026-08-31T08:00:00.000Z",
  analysisTextMode: "feed_excerpt", publisher: { id: "p1", name: "The Ledger", domain: "ledger.example" }, score: 0.81,
  proposedStory: { id: "s1", slug: "grid-interconnector", title: "Grid interconnector delayed", category: "business" }, ...overrides,
});
const storySummary = (id: string, title: string) => ({
  id, slug: id, title, summary: null, category: "business", firstSeenAt: "2026-08-30T00:00:00Z", lastSeenAt: "2026-08-31T00:00:00Z",
  lastUpdatedAt: "2026-08-31T00:00:00Z", articleCount: 2, coverageSpectrum: { left: 0, centre: 0, right: 0, unrated: 0, total: 0, blindspot: null },
});

// Writes answer `command`; the review queue, the Story picker and the console payload answer their own reads.
function mockConsole({ payload = adminPayload(), pending = [] as Record<string, unknown>[] | null, command = jsonResponse({ status: "accepted" }, 202) } = {}) {
  vi.mocked(fetch).mockImplementation((input, init) => {
    const url = String(input);
    const method = (init as RequestInit | undefined)?.method;
    if (method && method !== "GET") return Promise.resolve(command);
    if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
    if (url.startsWith("/api/v1/clustering/pending")) {
      return pending === null ? new Promise<Response>(() => {}) : Promise.resolve(jsonResponse(listEnvelope(pending)));
    }
    if (url.startsWith("/api/v1/graph/merge-proposals")) return Promise.resolve(jsonResponse({ ...listEnvelope([]), retainedDays: 7 }));
    if (url.startsWith("/api/v1/stories")) {
      return Promise.resolve(jsonResponse(listEnvelope([storySummary("s1", "Grid interconnector delayed"), storySummary("s2", "Interconnector timetable slips")])));
    }
    return Promise.resolve(jsonResponse(payload));
  });
}
const callTo = (path: string) => vi.mocked(fetch).mock.calls.find(([input]) => String(input) === path);

describe("Clustering runs register", () => {
  it("distinguishes 'clustering has not run yet' from a broken register", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    const runs = await screen.findByRole("region", { name: "Clustering runs" });
    expect(within(runs).getByText(/Clustering has not run yet/)).toBeInTheDocument();
  });

  it("registers a ClusteringRun with the counts an operator reads it for", async () => {
    mockConsole({
      payload: adminPayload({
        clusteringRuns: [{
          id: "k1", status: "succeeded", startedAt: "2026-08-31T10:00:00.000Z", completedAt: "2026-08-31T10:00:20.000Z", embedded: 12, considered: 12,
          assigned: 4, heldForReview: 1, seeded: 5, unclustered: 2, storiesCreated: 3, errorSummary: null,
        }],
      }),
    });
    renderWithProviders(<AdminDashboard />);
    const row = within(await screen.findByRole("region", { name: "Clustering runs" })).getByRole("listitem");
    // considered 12 = assigned 4 + held 1 + seeded 5 + unclustered 2: the ledger ADR-0026 makes the run answerable by.
    for (const [term, value] of [["Considered", "12"], ["Assigned", "4"], ["Held", "1"], ["Seeded", "5"], ["Unclustered", "2"], ["New Stories", "3"], ["Embedded", "12"]]) {
      expect(within(row).getByText(term).closest("div")).toHaveTextContent(value);
    }
    expect(within(row).getByRole("link", { name: "3" })).toHaveAttribute("href", "/stories?clusteringRunId=k1");
  });

  it("queues the clustering pass and says so, rather than claiming it clustered", async () => {
    mockConsole({ command: jsonResponse({ status: "accepted" }, 202) });
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: "Run clustering" }));
    expect(callTo("/api/v1/clustering/runs")?.[1]).toMatchObject({ method: "POST" });
    const runs = screen.getByRole("region", { name: "Clustering runs" });
    expect(await within(runs).findByRole("status")).toHaveTextContent("Clustering queued");
    expect(within(runs).getByRole("status")).toHaveTextContent("uv run tessera clustering-worker");
    expect(within(runs).getByText(/Clustering has not run yet/)).toBeInTheDocument(); // no run has happened, so the ledger is not optimistic
  });

  it("states a refused trigger in its own register", async () => {
    mockConsole({ command: jsonResponse({ error: "Could not reach the queue" }, 500) });
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: "Run clustering" }));
    expect(await within(screen.getByRole("region", { name: "Clustering runs" })).findByRole("alert")).toHaveTextContent("Could not reach the queue");
  });
});

describe("Clustering review register", () => {
  it("states that the review queue is loading while the rest of the console is not", async () => {
    mockConsole({ pending: null });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Clustering review" });
    expect(within(review).getByRole("status")).toHaveTextContent(/Loading the review queue/);
    expect(screen.getByRole("region", { name: "Publishers" })).toBeInTheDocument();
  });

  it("offers a retry when the review queue alone cannot be loaded", async () => {
    vi.mocked(fetch).mockImplementation((input) => {
      const url = String(input);
      if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
      if (url.startsWith("/api/v1/clustering/pending")) return Promise.resolve(jsonResponse({ error: "Review queue unavailable" }, 500));
      if (url.startsWith("/api/v1/graph/merge-proposals")) return Promise.resolve(jsonResponse({ ...listEnvelope([]), retainedDays: 7 }));
      if (url.startsWith("/api/v1/stories")) return Promise.resolve(jsonResponse(listEnvelope([])));
      return Promise.resolve(jsonResponse(adminPayload()));
    });
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Clustering review" });
    expect(await within(review).findByRole("alert")).toHaveTextContent("Review queue unavailable");
    expect(within(review).getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("distinguishes an empty review queue from a broken one", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    const review = await screen.findByRole("region", { name: "Clustering review" });
    expect(await within(review).findByText(/Nothing is waiting on a decision/)).toBeInTheDocument();
  });

  it("registers each proposal with its score and the Story it would join", async () => {
    mockConsole({ pending: [pendingAssignment()] });
    renderWithProviders(<AdminDashboard />);
    const row = await within(await screen.findByRole("region", { name: "Clustering review" })).findByRole("listitem");
    expect(within(row).getByText("Score").closest("div")).toHaveTextContent("0.81");
    // The proposed Story opens; the Article does not, because a pending Article has no record page.
    expect(within(row).getByRole("link", { name: "Grid interconnector delayed" })).toHaveAttribute("href", "/stories/s1");
    expect(within(row).queryByRole("link", { name: /Grid operator revises/ })).toBeNull();
  });

  it("states an absent score rather than crashing on it", async () => {
    mockConsole({ pending: [pendingAssignment({ score: null })] });
    renderWithProviders(<AdminDashboard />);
    const row = await within(await screen.findByRole("region", { name: "Clustering review" })).findByRole("listitem");
    expect(within(row).getByText("Score").closest("div")).toHaveTextContent("unscored");
  });

  it.each([["Accept", "accept"], ["Reject", "reject"]])("sends the %s decision for the proposal it sits beside", async (label, decision) => {
    mockConsole({ pending: [pendingAssignment()], command: jsonResponse({ articleId: "a1", storyId: "s1", decision }) });
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: label }));
    expect(callTo("/api/v1/clustering/pending/a1")?.[1]).toMatchObject({ method: "PATCH", body: JSON.stringify({ decision }) });
  });

  it("states a refused decision in the review register rather than blanking the console", async () => {
    mockConsole({ pending: [pendingAssignment()], command: jsonResponse({ error: "Pending assignment not found" }, 404) });
    renderWithProviders(<AdminDashboard />);
    await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
    const review = await screen.findByRole("region", { name: "Clustering review" });
    expect(within(review).getByRole("alert")).toHaveTextContent("Pending assignment not found");
    expect(screen.getByRole("region", { name: "Publishers" })).toBeInTheDocument();
  });

  // #100: the queue paginates rather than silently truncating, and a decision on the last row of the last page steps back.
  it("decides a proposal from page 2 and steps back when the page it was on empties", async () => {
    let decided = false;
    const held = (n: number) => Array.from({ length: n }, (_, i) => pendingAssignment({ id: `a${i + 1}`, title: `Held report ${i + 1}` }));
    vi.mocked(fetch).mockImplementation((input, init) => {
      const url = String(input);
      const method = (init as RequestInit | undefined)?.method;
      if (url.startsWith("/api/v1/admin/publishers")) return Promise.resolve(jsonResponse(publisherPage));
      if (method === "PATCH") {
        decided = true;
        return Promise.resolve(jsonResponse({ articleId: "a11", storyId: "s1", decision: "accept" }));
      }
      if (url.startsWith("/api/v1/clustering/pending?page=2")) {
        return Promise.resolve(jsonResponse(listEnvelope(decided ? [] : [pendingAssignment({ id: "a11" })], { page: 2, total: decided ? 10 : 11, totalPages: decided ? 1 : 2 })));
      }
      if (url.startsWith("/api/v1/clustering/pending")) return Promise.resolve(jsonResponse(listEnvelope(held(10), { total: decided ? 10 : 11, totalPages: decided ? 1 : 2 })));
      if (url.startsWith("/api/v1/graph/merge-proposals")) return Promise.resolve(jsonResponse({ ...listEnvelope([]), retainedDays: 7 }));
      if (url.startsWith("/api/v1/stories")) return Promise.resolve(jsonResponse(listEnvelope([])));
      return Promise.resolve(jsonResponse(adminPayload()));
    });
    renderWithProviders(<AdminDashboard />);

    const review = await screen.findByRole("region", { name: "Clustering review" });
    expect(await within(review).findByText("11 awaiting a decision")).toBeInTheDocument();
    expect(await within(review).findByText("Entries 1–10 of 11 · Page 1 of 2")).toBeInTheDocument();
    await userEvent.click(within(review).getByRole("button", { name: "Next" }));
    expect(await within(review).findByText("Entries 11–11 of 11 · Page 2 of 2")).toBeInTheDocument();
    expect(callTo("/api/v1/clustering/pending?page=2")).toBeDefined();

    await userEvent.click(within(review).getByRole("button", { name: "Accept" }));
    expect(callTo("/api/v1/clustering/pending/a11")?.[1]).toMatchObject({ method: "PATCH", body: JSON.stringify({ decision: "accept" }) });
    expect(await within(review).findByText("Entries 1–10 of 10 · Page 1 of 1")).toBeInTheDocument();
  });
});

describe("Story merge register", () => {
  async function pickStory(register: HTMLElement, label: RegExp, title: string) {
    await userEvent.type(await within(register).findByLabelText(label), title.slice(0, 8));
    await userEvent.click(await screen.findByRole("option", { name: new RegExp(title) }));
  }

  it("merges the pair an operator chooses, naming the survivor first", async () => {
    mockConsole({ command: jsonResponse({ survivorStoryId: "s1", mergedStoryId: "s2", movedArticles: 4 }) });
    renderWithProviders(<AdminDashboard />);
    const register = await screen.findByRole("region", { name: "Story merge" });
    await pickStory(register, /Surviving Story/, "Grid interconnector delayed");
    await pickStory(register, /Merged into it/, "Interconnector timetable slips");
    await userEvent.click(within(register).getByRole("button", { name: "Merge" }));
    expect(callTo("/api/v1/clustering/merges")?.[1]).toMatchObject({ method: "POST", body: JSON.stringify({ survivorStoryId: "s1", mergedStoryId: "s2" }) });
    // Done, not queued: the Stories are one Story already.
    expect(await within(register).findByRole("status")).toHaveTextContent(/4 Articles moved/);
  });

  it("does not offer a merge until two different Stories are named", async () => {
    mockConsole();
    renderWithProviders(<AdminDashboard />);
    const register = await screen.findByRole("region", { name: "Story merge" });
    const command = await within(register).findByRole("button", { name: "Merge" });
    expect(command).toBeDisabled();
    await pickStory(register, /Surviving Story/, "Grid interconnector delayed");
    await pickStory(register, /Merged into it/, "Grid interconnector delayed"); // the one pair the command must never send
    expect(command).toBeDisabled();
    await userEvent.click(within(register).getAllByRole("button", { name: /Merged into it/ })[0]);
    await pickStory(register, /Merged into it/, "Interconnector timetable slips");
    expect(command).toBeEnabled();
  });

  it("states a refused merge in its own register", async () => {
    mockConsole({ command: jsonResponse({ error: "A Story in the Curated Corpus cannot be merged" }, 422) });
    renderWithProviders(<AdminDashboard />);
    const register = await screen.findByRole("region", { name: "Story merge" });
    await pickStory(register, /Surviving Story/, "Grid interconnector delayed");
    await pickStory(register, /Merged into it/, "Interconnector timetable slips");
    await userEvent.click(within(register).getByRole("button", { name: "Merge" }));
    expect(await within(register).findByRole("alert")).toHaveTextContent("Curated Corpus");
    expect(screen.getByRole("region", { name: "Publishers" })).toBeInTheDocument();
  });
});
