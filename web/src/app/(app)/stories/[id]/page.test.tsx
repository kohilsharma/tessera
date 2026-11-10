import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoryDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

vi.mock("next/navigation", () => ({ useParams: () => ({ id: "s1" }) }));

beforeEach(() => vi.clearAllMocks());

const publisher = { id: "p1", name: "Meridian Wire", domain: "meridianwire.example" };

const article = {
  id: "a1",
  title: "Pilot line targets 2027 output",
  url: "https://meridianwire.example/pilot-line",
  publishedAt: "2026-01-04T00:00:00Z",
  analysisTextMode: "feed_excerpt" as const,
  publisher,
};

const story = {
  id: "s1",
  slug: "semiconductor-alliance",
  title: "Semiconductor alliance moves to fabrication",
  summary: "Four Publishers report a pilot target.",
  category: "technology" as const,
  firstSeenAt: "2026-01-02T00:00:00Z",
  lastSeenAt: "2026-01-09T00:00:00Z",
  lastUpdatedAt: "2026-01-08T00:00:00Z",
  articleCount: 2,
  coverageSpectrum: { left: 1, centre: 1, right: 0, unrated: 0, total: 2, blindspot: null },
  articles: [article, { ...article, id: "a2", title: "Subsidy timing still unresolved" }],
};

function renderStory() {
  vi.mocked(fetch).mockResolvedValue(jsonResponse(story));
  return renderWithProviders(<StoryDetailPage />);
}

describe("Story detail — the record masthead", () => {
  // Chapter 04 item 8: the ledger facts moved from the mast into the rail, where
  // chapter 02's content list says a record's facts travel.
  it("states category, the coverage window, and the publisher count in the rail ledger", async () => {
    renderStory();

    const ledger = within(await screen.findByRole("region", { name: "Ledger" }));
    expect(screen.getByRole("heading", { level: 1, name: story.title })).toBeInTheDocument();
    expect(ledger.getByText("technology")).toBeInTheDocument();
    expect(ledger.getByText(new Date(story.firstSeenAt).toLocaleDateString())).toBeInTheDocument();
    expect(ledger.getByText(new Date(story.lastSeenAt).toLocaleDateString())).toBeInTheDocument();
    // Both articles in the fixture are one Publisher's, and the count says so.
    expect(ledger.getByText("1 publisher")).toBeInTheDocument();
  });

  it("links the Coverage count to the coverage section it counts", async () => {
    renderStory();

    const ledger = within(await screen.findByRole("region", { name: "Ledger" }));
    expect(ledger.getByRole("link", { name: "2 articles" })).toHaveAttribute("href", "#coverage");
    // The section the anchor names exists on the same page.
    expect(screen.getByRole("region", { name: "Coverage" })).toHaveAttribute("id", "coverage");
  });

  // Item 8: coverage has its own section above the timeline — the reporting is
  // what everything else on this page cites, so it is listed as itself.
  it("lists each Article with its Publisher and publication date", async () => {
    renderStory();

    const register = within(await screen.findByRole("region", { name: "Coverage" }));
    const entry = within(register.getAllByRole("listitem")[0]);
    expect(entry.getByRole("link", { name: article.title })).toHaveAttribute("href", "/articles/a1");
    expect(entry.getByText(publisher.name)).toBeInTheDocument();
    expect(entry.getByText(new Date(article.publishedAt).toLocaleDateString())).toBeInTheDocument();
  });

  it("offers the way back to the Stories index", async () => {
    renderStory();

    expect(await screen.findByRole("link", { name: "Back to Stories" })).toHaveAttribute(
      "href",
      "/stories",
    );
  });
});

describe("Story detail — the coverage register", () => {
  it("narrows the coverage list by title and by publisher as you type", async () => {
    renderStory();

    const coverage = within(await screen.findByRole("region", { name: "Coverage" }));
    expect(coverage.getAllByRole("listitem")).toHaveLength(2);

    // By title: the fixture's second Article is the only one that matches.
    await userEvent.type(coverage.getByLabelText("Search"), "Subsidy");
    expect(coverage.getAllByRole("listitem")).toHaveLength(1);
    expect(coverage.getByRole("link", { name: "Subsidy timing still unresolved" })).toBeInTheDocument();
    expect(coverage.queryByRole("link", { name: article.title })).not.toBeInTheDocument();

    // By publisher: both Articles are one Publisher's, so both match.
    await userEvent.clear(coverage.getByLabelText("Search"));
    await userEvent.type(coverage.getByLabelText("Search"), "meridian");
    expect(coverage.getAllByRole("listitem")).toHaveLength(2);

    // And a match for neither is its own empty screen, distinct from a Story
    // with no accepted reporting at all.
    await userEvent.clear(coverage.getByLabelText("Search"));
    await userEvent.type(coverage.getByLabelText("Search"), "quantum");
    expect(coverage.getByText('No coverage matches "quantum".')).toBeInTheDocument();
  });
});

describe("Story detail — absence, refusal, retry", () => {
  it("states absence without offering Retry, and links back to the index", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Story not found" }, 404));
    renderWithProviders(<StoryDetailPage />);
    expect(await screen.findByText(/not found/)).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/stories");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("states a refusal as restricted, without Retry", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "You do not have access to this resource" }, 403));
    renderWithProviders(<StoryDetailPage />);
    expect(await screen.findByRole("alert", { name: "Restricted to your role" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("offers Retry after a server error and recovers", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Temporarily unavailable" }, 500));
    renderWithProviders(<StoryDetailPage />);
    await screen.findByText(/Temporarily unavailable/);
    vi.mocked(fetch).mockResolvedValue(jsonResponse(story));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: story.title, level: 1 })).toBeInTheDocument();
  });

  it("says a Story with no accepted reporting has none, which is not a failed request", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ ...story, articleCount: 0, articles: [] }));
    renderWithProviders(<StoryDetailPage />);
    expect(await screen.findByText("This Story has no accepted reporting yet.")).toBeInTheDocument();
  });

  it("asks the API for the id in the address, and only for the record and who is reading it", async () => {
    renderStory();
    await screen.findByRole("heading", { name: story.title, level: 1 });
    // No analysis is asked for until the identity says whose Lens it is.
    expect(vi.mocked(fetch).mock.calls.map(([input]) => String(input))).toEqual(["/api/v1/stories/s1", "/api/v1/auth/me"]);
  });

  it("draws the coverage spectrum and the rater's credit in the rail", async () => {
    renderStory();
    const rail = within(await screen.findByRole("region", { name: "Coverage spectrum" }));
    expect(rail.getByRole("img", { name: /Coverage spectrum: 1 left, 1 centre, 0 right/ })).toBeInTheDocument();
    expect(rail.getByRole("link", { name: "AllSides Media Bias Ratings™" })).toBeInTheDocument();
  });
});
