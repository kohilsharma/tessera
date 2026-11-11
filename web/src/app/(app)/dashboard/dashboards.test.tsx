import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import AdminDashboard from "./AdminDashboard";
import StudentDashboard from "./StudentDashboard";

// Ported from frontend/src/pages/dashboards.test.tsx (S01-13): the Student dashboard, the Admin registers whose data this
// ticket serves (accounts, corpus counts, publishers) and the shared loading and error states. The Admin registers that
// need later tickets' routes are placeholders here, so their tests arrive with those tickets. jsdom does no layout, so how
// the pages look is the visual parity run's, not a test's.

describe("Student dashboard", () => {
  it("lists each Brief as a row opening its record", async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({
        role: "student",
        studyCollections: [{ id: "b1", title: "Grid resilience", category: "technology" }],
        flashcards: { dueCount: 3, totalCount: 8, nextDueAt: null },
      }),
    );

    renderWithProviders(<StudentDashboard />);

    expect(await screen.findByRole("heading", { level: 1, name: "Your desk" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Flashcards" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "My Briefs" })).toBeInTheDocument();
    const collectionLink = await screen.findByRole("link", { name: "Grid resilience" });
    const row = collectionLink.closest("li")!;
    expect(collectionLink).toHaveAttribute("href", "/briefs/b1");
    expect(within(row).getByText("technology")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review 3 flashcards" })).toHaveAttribute("href", "/study");
    expect(screen.getByText("8")).toBeInTheDocument();
  });

  it("offers a way to start one when there are no Briefs", async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ role: "student", studyCollections: [], flashcards: { dueCount: 0, totalCount: 0, nextDueAt: null } }),
    );

    renderWithProviders(<StudentDashboard />);

    expect(await screen.findByText(/No Briefs yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Start one" })).toHaveAttribute("href", "/briefs/new");
    expect(screen.getByRole("link", { name: "Make your first flashcards" })).toHaveAttribute("href", "/study");
  });

  it("states that it is loading, and a refusal or failure as an alert", async () => {
    vi.mocked(fetch).mockReturnValue(new Promise<Response>(() => {}));
    const { unmount } = renderWithProviders(<StudentDashboard />);
    expect(screen.getByRole("status")).toHaveTextContent(/Loading your dashboard/);
    unmount();

    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "You do not have access to this resource" }, 403));
    renderWithProviders(<StudentDashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("You do not have access to this resource");
    expect(screen.getByRole("link", { name: "Go to your dashboard" })).toHaveAttribute("href", "/dashboard");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
});

describe("Admin dashboard", () => {
  const rated = {
    id: "p2",
    name: "Fox News",
    domain: "foxnews.com",
    termsClass: "licensed",
    articleCount: 3,
    leaning: {
      rating: "right",
      label: "Right",
      band: "right",
      source: {
        name: "AllSides",
        attribution: "AllSides Media Bias Ratings™. AllSides Technologies, Inc. Retrieved September 2026.",
        url: "https://www.allsides.com/media-bias/media-bias-ratings",
        licence: "CC BY-NC 4.0",
        licenceUrl: "https://creativecommons.org/licenses/by-nc/4.0/",
      },
    },
  };
  const unrated = { id: "p1", name: "The Ledger", domain: "ledger.example", termsClass: "internal_only", articleCount: 7, leaning: null };
  const publisherPage = { page: 1, pageSize: 20, total: 2, totalPages: 1, corpusWidestArticleCount: 7, q: "", items: [unrated, rated] };

  const payload = {
    role: "admin",
    userCounts: { student: 4, investor: 2, admin: 1 },
    corpusCounts: {
      analysisModes: [
        { mode: "metadata_only", articleCount: 40106, clusteredCount: 0 },
        { mode: "feed_excerpt", articleCount: 180, clusteredCount: 4 },
        { mode: "api_content", articleCount: 499, clusteredCount: 61 },
        { mode: "licensed_full_text", articleCount: 0, clusteredCount: 0 },
        { mode: "manual_fixture", articleCount: 32, clusteredCount: 27 },
      ],
      stories: { total: 30, curated: 12, insideRecencyWindow: 16 },
      assignments: { autoAccepted: 75, pendingReview: 17, unassigned: 40725 },
      publishers: 4540,
      entities: 412,
      entityEdges: 3306,
      mergeProposalsOutstanding: 724,
      users: [
        { role: "student", active: 4, inactive: 1 },
        { role: "investor", active: 2, inactive: 0 },
        { role: "admin", active: 1, inactive: 0 },
      ],
      recencyWindowHours: 168,
    },
    connectors: [],
    ingestionRuns: [],
    clusteringRuns: [],
    entityResolutionRuns: [],
    promptClaimCountRange: { min: 2, max: 8 },
    promptTemplates: [],
  };

  function mockConsole(publishers: (url: URL) => Response | Promise<Response> = () => jsonResponse(publisherPage)) {
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = new URL(String(input), "https://console.test");
      return url.pathname === "/api/v1/admin/publishers" ? publishers(url) : jsonResponse(payload);
    });
  }
  const dashboardRequests = () =>
    vi.mocked(fetch).mock.calls.filter(([input]) => String(input).startsWith("/api/v1/dashboard/admin")).length;

  it("keeps the reference's register order, with a placeholder naming the ticket for each one a later ticket owns", async () => {
    mockConsole();

    renderWithProviders(<AdminDashboard />);

    expect(await screen.findByRole("heading", { level: 1, name: "Operator console" })).toBeInTheDocument();
    const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(headings).toEqual([
      "Accounts", "Corpus counts", "Ingestion connectors", "Ingestion runs", "Clustering runs", "Entity resolution runs",
      "Clustering review", "Entity merge review", "Story merge", "Prompt versions", "Publishers",
    ]);
    const owners: Record<string, string> = {
      "Ingestion connectors": "S01-19 (#138)", "Ingestion runs": "S01-19 (#138)", "Clustering runs": "S01-21 (#140)",
      "Entity resolution runs": "S01-22 (#141)", "Clustering review": "S01-21 (#140)", "Entity merge review": "S01-22 (#141)",
      "Story merge": "S01-21 (#140)",
    };
    for (const [heading, ticket] of Object.entries(owners)) {
      expect(within(screen.getByRole("region", { name: heading })).getByRole("status")).toHaveTextContent(ticket);
    }
  });

  it("counts the accounts per role and links to their management", async () => {
    mockConsole();

    renderWithProviders(<AdminDashboard />);

    const accounts = await screen.findByRole("region", { name: "Accounts" });
    expect(within(accounts).getByText("4")).toBeInTheDocument();
    expect(within(accounts).getByRole("link", { name: "Manage users" })).toHaveAttribute("href", "/admin/users");
  });

  it("shows the publishers with their Terms Class, leaning and the credit the ratings are licensed under", async () => {
    mockConsole();

    renderWithProviders(<AdminDashboard />);

    const publishers = await screen.findByRole("region", { name: "Publishers" });
    expect(await within(publishers).findByText("ledger.example")).toBeInTheDocument();
    expect(within(publishers).getByText("7")).toBeInTheDocument();
    expect(within(publishers).getByText("Internal only")).toBeInTheDocument();
    expect(within(publishers).getByText("Right")).toBeInTheDocument();
    expect(within(publishers).getByText("No published rating")).toBeInTheDocument();
    expect(within(publishers).getByText(/AllSides Media Bias Ratings/)).toBeInTheDocument();
    expect(within(publishers).getByRole("link", { name: "CC BY-NC 4.0" })).toBeInTheDocument();
  });

  it("states the corpus counts, with the two surprises labelled as answers", async () => {
    mockConsole();

    renderWithProviders(<AdminDashboard />);

    const counts = await screen.findByRole("region", { name: "Corpus counts" });
    expect(within(counts).getByText("Metadata only")).toBeInTheDocument();
    expect(within(counts).getByText("Extracted text")).toBeInTheDocument();
    expect(within(counts).getByText("Manual fixture")).toBeInTheDocument();
    expect(within(counts).getByText(/40,106 Articles hold metadata only and can never cluster/)).toBeInTheDocument();
    expect(within(counts).getByText(/14 of 30 Stories sit outside the 168-hour recency window/)).toBeInTheDocument();
    expect(within(counts).getByText("Publishers")).toBeInTheDocument();
    expect(within(counts).getByText("4540")).toBeInTheDocument();
    expect(within(counts).getByText("724")).toBeInTheDocument();
    expect(within(counts).getByText("student accounts")).toBeInTheDocument();
  });

  it("states that it is loading, and an error when the console cannot be loaded", async () => {
    vi.mocked(fetch).mockReturnValue(new Promise<Response>(() => {}));
    const { unmount } = renderWithProviders(<AdminDashboard />);
    expect(screen.getByRole("status")).toHaveTextContent(/Loading your dashboard/);
    unmount();

    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Database unreachable" }, 500));
    renderWithProviders(<AdminDashboard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Database unreachable");
  });

  it.each(["server", "network"])("retries a dashboard %s failure and recovers", async (failure) => {
    if (failure === "network") vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    else vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ error: "Database unreachable" }, 500));

    renderWithProviders(<AdminDashboard />);

    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByRole("link", { name: "Go to your dashboard" })).not.toBeInTheDocument();
    mockConsole();
    await userEvent.click(retry);
    expect(await screen.findByRole("heading", { level: 1, name: "Operator console" })).toBeInTheDocument();
    expect(dashboardRequests()).toBe(2);
  });

  it("directs an empty Publisher register to clone setup without a reference seed command", async () => {
    mockConsole(() => jsonResponse({ ...publisherPage, total: 0, items: [] }));

    renderWithProviders(<AdminDashboard />);

    expect(await screen.findByText("No publishers. Restore and adopt a corpus clone using server/README.md.")).toBeInTheDocument();
    expect(screen.queryByText(/npm run seed/)).not.toBeInTheDocument();
  });

  it("keeps Publisher loading and retry local to its register", async () => {
    let finish: (response: Response) => void = () => {};
    let attempts = 0;
    mockConsole(() => {
      attempts += 1;
      return attempts === 1 ? new Promise<Response>((resolve) => { finish = resolve; }) : jsonResponse(publisherPage);
    });

    renderWithProviders(<AdminDashboard />);

    const publishers = await screen.findByRole("region", { name: "Publishers" });
    expect(within(publishers).getByText("Loading Publishers...")).toBeInTheDocument();
    const initialDashboardRequests = dashboardRequests();
    finish(jsonResponse({ error: "Publisher read unavailable" }, 500));
    expect(await within(publishers).findByText("Publisher read unavailable")).toBeInTheDocument();
    await userEvent.click(within(publishers).getByRole("button", { name: "Retry" }));
    expect(await within(publishers).findByText("ledger.example")).toBeInTheDocument();
    expect(attempts).toBe(2);
    expect(dashboardRequests()).toBe(initialDashboardRequests);
  });

  it("pages and searches only Publishers", async () => {
    const requests: URL[] = [];
    mockConsole((url) => {
      requests.push(url);
      const page = Number(url.searchParams.get("page") ?? 1);
      const q = url.searchParams.get("q") ?? "";
      return jsonResponse({ ...publisherPage, page, q, total: q ? 0 : 41, totalPages: q ? 1 : 3, items: q ? [] : [unrated, rated] });
    });

    renderWithProviders(<AdminDashboard />);

    const publishers = await screen.findByRole("region", { name: "Publishers" });
    expect(await within(publishers).findByText(/Page 1 of 3/)).toBeInTheDocument();
    const initialDashboardRequests = dashboardRequests();
    await userEvent.click(within(publishers).getByRole("button", { name: "Next" }));
    expect(await within(publishers).findByText(/Page 2 of 3/)).toBeInTheDocument();
    expect(requests).toHaveLength(2);
    await userEvent.type(within(publishers).getByRole("searchbox"), "zzz");
    expect(await within(publishers).findByText(/No publisher matches that name/i)).toBeInTheDocument();
    expect(requests).toHaveLength(3);
    expect(requests[2].searchParams.get("q")).toBe("zzz");
    expect(requests[2].searchParams.get("page")).toBe("1");
    expect(dashboardRequests()).toBe(initialDashboardRequests);
  });
  describe("Prompt versions", () => {
    const params = { tone: "plainer", lensEmphasis: "", claimCount: { min: 2, max: 8 }, surfacedClaimTypes: ["consensus", "source_specific"] };
    const templates = [
      { id: "t1", version: "2026-09-03", params, isCurrent: true, createdAt: "2026-09-03T00:00:00.000Z", generationRunCount: 4 },
      { id: "t2", version: "2026-10-01", params, isCurrent: false, createdAt: "2026-10-01T00:00:00.000Z", generationRunCount: 0 },
    ];
    const promptRequests = () =>
      vi.mocked(fetch).mock.calls.filter(([input]) => String(input).startsWith("/api/v1/prompt-templates"));

    function mockWithTemplates(rows: unknown[]) {
      vi.mocked(fetch).mockImplementation(async (input, init) => {
        const url = new URL(String(input), "https://console.test");
        if (url.pathname === "/api/v1/admin/publishers") return jsonResponse(publisherPage);
        if (url.pathname.startsWith("/api/v1/prompt-templates")) {
          return jsonResponse({ ...templates[1], ...(init?.method === "POST" ? { version: "2026-11-01", isCurrent: false } : {}) });
        }
        return jsonResponse({ ...payload, promptTemplates: rows });
      });
    }

    it("says there are none, and that the shipped prompt serves until one exists", async () => {
      mockWithTemplates([]);
      renderWithProviders(<AdminDashboard />);

      const region = await screen.findByRole("region", { name: "Prompt versions" });
      expect(within(region).getByText(/No prompt versions/)).toBeInTheDocument();
      expect(within(region).getByText(/shipped prompt/)).toBeInTheDocument();
    });

    it("lists each version with its status and offers Make current only on a retained one", async () => {
      mockWithTemplates(templates);
      renderWithProviders(<AdminDashboard />);

      const region = await screen.findByRole("region", { name: "Prompt versions" });
      expect(within(region).getByText("2026-10-01")).toBeInTheDocument();
      expect(within(region).getByText("Current")).toBeInTheDocument();
      expect(within(region).getByText("Retained")).toBeInTheDocument();
      expect(within(region).getAllByRole("button", { name: "Make current" })).toHaveLength(1);
    });

    it("makes a version current with a PATCH and refetches the console", async () => {
      mockWithTemplates(templates);
      renderWithProviders(<AdminDashboard />);
      const region = await screen.findByRole("region", { name: "Prompt versions" });
      const before = dashboardRequests();

      await userEvent.click(within(region).getByRole("button", { name: "Make current" }));

      expect(await within(region).findByText(/Version 2026-10-01 is current/)).toBeInTheDocument();
      const [url, init] = promptRequests()[0]!;
      expect(String(url)).toBe("/api/v1/prompt-templates/t2");
      expect(init?.method).toBe("PATCH");
      expect(JSON.parse(String(init?.body))).toEqual({ isCurrent: true });
      await vi.waitFor(() => expect(dashboardRequests()).toBeGreaterThan(before));
    });

    it("creates a version with a POST of the form's parameters", async () => {
      mockWithTemplates(templates);
      renderWithProviders(<AdminDashboard />);
      const region = await screen.findByRole("region", { name: "Prompt versions" });
      const create = within(region).getByRole("button", { name: "Create version" });
      expect(create).toBeDisabled();

      await userEvent.type(within(region).getByLabelText(/Version label/), "2026-11-01");
      await userEvent.type(within(region).getByLabelText(/Tone/), "terse");
      await userEvent.click(create);

      expect(await within(region).findByText(/Version 2026-11-01 created/)).toBeInTheDocument();
      const [url, init] = promptRequests()[0]!;
      expect(String(url)).toBe("/api/v1/prompt-templates");
      expect(init?.method).toBe("POST");
      expect(JSON.parse(String(init?.body))).toEqual({
        version: "2026-11-01",
        params: {
          tone: "terse",
          lensEmphasis: "",
          claimCount: { min: 3, max: 6 },
          surfacedClaimTypes: ["consensus", "source_specific", "contradiction"],
        },
      });
    });
  });
});
