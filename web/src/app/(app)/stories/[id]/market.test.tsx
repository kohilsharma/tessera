import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoryDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import type { MarketPanel, MarketRead, UserRole } from "@/api/client";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "s1" }),
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  usePathname: () => "/stories/s1",
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => vi.clearAllMocks());

// Ported from the market cases in frontend/src/pages/records.test.tsx (S01-16, #135), plus the market read and watchlist
// commands, which the reference leaves untested.

const story = {
  id: "s1",
  slug: "semiconductor-alliance",
  title: "Semiconductor alliance moves to fabrication",
  summary: null,
  category: "technology" as const,
  firstSeenAt: "2026-01-02T00:00:00Z",
  lastSeenAt: "2026-01-09T00:00:00Z",
  lastUpdatedAt: "2026-01-08T00:00:00Z",
  articleCount: 0,
  coverageSpectrum: { left: 0, centre: 0, right: 0, unrated: 0, total: 0, blindspot: null },
  articles: [],
};

const market: MarketPanel[] = [
  {
    entity: { id: "entity-1", canonicalName: "NVIDIA Corporation", ticker: "NVDA" },
    quote: { ticker: "NVDA", price: 101.25, change: 1.25, changePercent: 2.5, previousClose: 100, asOf: "2026-09-03T20:00:00Z", source: "equibles" },
    indicators: { sma50: 98.5, rsi14: 61.2, volatility: 24.4 },
    series: [
      { date: "2026-09-01T00:00:00Z", close: 99, adjClose: 99 },
      { date: "2026-09-02T00:00:00Z", close: 100, adjClose: 100 },
    ],
  },
];

const simulatedMarket: MarketPanel[] = [{ ...market[0], quote: { ...market[0].quote, source: "mock" } }];

const marketRead: MarketRead = {
  read: "The reporting and the indicators are shown together without a causal conclusion.",
  citations: ["A1"],
  contentHash: "h",
  provider: "mock",
  model: "mock",
  generatedAt: "2026-09-03T21:00:00Z",
  evidenceSetId: "e1",
  citationDetails: [{ evidenceId: "A1", articleId: "a1", title: "Pilot line", publisherName: "Meridian Wire", publishedAt: "2026-01-04T00:00:00Z" }],
};

/** Serves the Story (with `body` overrides), the caller's identity, and `post` for market-read and watchlist writes. */
function render(role: UserRole, body: Record<string, unknown> = {}, post?: (path: string) => Promise<Response>) {
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST" && post) return post(path);
    if (path.includes("/auth/me")) return jsonResponse({ id: role, email: `${role}@example.com`, role, colorMode: "light" });
    if (path.includes("/timeline")) return jsonResponse({ from: null, to: null, granularity: "day", points: [], events: [], volume: [] });
    if (path.includes("/analysis")) return jsonResponse(null);
    return jsonResponse({ ...story, ...body });
  });
  return renderWithProviders(<StoryDetailPage />);
}

describe("Story detail: the Investor market panel", () => {
  it("shows the panel with an absolute and percentage day change", async () => {
    render("investor", { market, marketStatus: "ready", marketTotal: 2 });

    const panel = await screen.findByRole("region", { name: "Investor panel" });
    expect(panel).toHaveTextContent("Showing 1 of 2");
    expect(panel).toHaveTextContent("+$1.25 (+2.50%)");
    expect(panel).toHaveTextContent("50-day average");
    expect(panel).toHaveTextContent("Source: Equibles.");
    const credit = within(panel).getByRole("link", { name: "Equibles" });
    expect(credit).toHaveAttribute("href", "https://equibles.com");
    expect(credit.getAttribute("rel")).not.toMatch(/nofollow|sponsored|ugc/); // their terms: a link search engines may count
    expect(panel).not.toHaveTextContent(/simulated/i);
  });

  // ADR-0036 item 9.
  it("says a Mock price is simulated and offers no market read over it", async () => {
    render("investor", { market: simulatedMarket, marketStatus: "ready", marketTotal: 1 });

    const panel = await screen.findByRole("region", { name: "Investor panel" });
    expect(panel).toHaveTextContent("These prices are simulated and come from no market. Market reads are off while they are.");
    expect(panel).toHaveTextContent("Source: Simulated, not a market price.");
    expect(within(panel).queryByRole("button", { name: /Generate market read/ })).not.toBeInTheDocument();
  });

  it("renders only the panel belonging to the signed-in role", async () => {
    render("student", { market, marketStatus: "ready", marketTotal: 1 });

    expect(await screen.findByRole("region", { name: "Analysis" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Investor panel" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Market intelligence" })).not.toBeInTheDocument();
  });

  it("puts Analysis above Market intelligence in the document", async () => {
    render("investor", { market, marketStatus: "ready", marketTotal: 2 });

    const analysis = await screen.findByRole("region", { name: "Analysis" });
    const intelligence = await screen.findByRole("region", { name: "Market intelligence" });
    expect(analysis.compareDocumentPosition(intelligence) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("says so when no organization has usable market data, and offers a retry when the provider is down", async () => {
    const { unmount } = render("investor", { market: null, marketStatus: "empty", marketTotal: 0 });
    expect(await screen.findByText(/No market data for this Story/)).toBeInTheDocument();
    unmount();

    render("investor", { market: null, marketStatus: "unavailable", marketTotal: 0 });
    expect(await screen.findByText("Market data could not be loaded from the provider.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("generates a market read and cites its sources", async () => {
    const posts: string[] = [];
    render("investor", { market, marketStatus: "ready", marketTotal: 1 }, async (path) => {
      posts.push(path);
      return jsonResponse({ marketRead });
    });

    await userEvent.setup().click(await screen.findByRole("button", { name: /Generate market read/ }));

    const panel = within(await screen.findByRole("region", { name: "Investor panel" }));
    expect(await panel.findByText(marketRead.read)).toBeInTheDocument();
    expect(posts).toEqual(["/api/v1/stories/s1/market-read"]);
    expect(panel.getByRole("link", { name: /Meridian Wire/ })).toHaveAttribute("href", "/articles/a1");
  });

  it("states why a market read failed, including the generation rate limit", async () => {
    render("investor", { market, marketStatus: "ready", marketTotal: 1 }, async () =>
      jsonResponse({ error: "Too many requests, please try again shortly" }, 429),
    );

    await userEvent.setup().click(await screen.findByRole("button", { name: /Generate market read/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not generate the market read: Too many requests");
    expect(screen.getByRole("button", { name: /Generate market read/ })).toBeEnabled();
  });

  it("adds the Ticker to the watchlist as a ticker item", async () => {
    const bodies: unknown[] = [];
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const path = String(input);
      if (init?.method === "POST") {
        bodies.push([path, JSON.parse(String(init.body))]);
        return jsonResponse({ id: "w1", kind: "ticker", value: "NVDA", createdAt: "2026-09-03T21:00:00Z" }, 201);
      }
      if (path.includes("/auth/me")) return jsonResponse({ id: "i", email: "i@example.com", role: "investor", colorMode: "light" });
      if (path.includes("/timeline")) return jsonResponse({ from: null, to: null, granularity: "day", points: [], events: [], volume: [] });
      if (path.includes("/analysis")) return jsonResponse(null);
      return jsonResponse({ ...story, market, marketStatus: "ready", marketTotal: 1 });
    });
    renderWithProviders(<StoryDetailPage />);

    await userEvent.setup().click(await screen.findByRole("button", { name: /Add to watchlist/ }));

    expect(await screen.findByText("Ticker added to your watchlist.")).toBeInTheDocument();
    expect(bodies).toEqual([["/api/v1/watchlist", { kind: "ticker", value: "NVDA" }]]);
  });
});
