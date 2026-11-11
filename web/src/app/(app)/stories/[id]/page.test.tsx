import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoryDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import type { Timeline } from "@/api/client";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "s1" }),
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  usePathname: () => "/stories/s1",
  useSearchParams: () => new URLSearchParams(),
}));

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

// #64. The timeline is a second GET on the same record, so every Story-detail render
// answers two — the record and its timeline — and `storyGet` is the one place that
// splits them.
const timeline: Timeline = {
  from: "2026-01-04T00:00:00Z",
  to: "2026-01-08T00:00:00Z",
  granularity: "day",
  points: [
    { ...article, storyId: story.id },
    { ...article, id: "a2", title: "Subsidy timing still unresolved", publishedAt: "2026-01-06T00:00:00Z", storyId: story.id },
  ],
  events: [
    { kind: "evidence_frozen", id: "e1", at: "2026-01-07T00:00:00Z", articleCount: 2 },
    { kind: "analysis_completed", id: "g1", at: "2026-01-08T00:00:00Z", lens: "student_context" },
  ],
  volume: [
    { periodStart: "2026-01-04T00:00:00Z", count: 1 },
    { periodStart: "2026-01-05T00:00:00Z", count: 0 },
    { periodStart: "2026-01-06T00:00:00Z", count: 1 },
    { periodStart: "2026-01-07T00:00:00Z", count: 0 },
    { periodStart: "2026-01-08T00:00:00Z", count: 0 },
  ],
};

// A Story-detail render answers the record, the identity and the timeline; only the timeline URL gets the timeline.
function answerWith(body: unknown, status = 200, overrides: Partial<Timeline> = {}) {
  vi.mocked(fetch).mockImplementation(async (input) =>
    String(input).includes("/timeline") ? jsonResponse({ ...timeline, ...overrides }) : jsonResponse(body, status),
  );
}

function renderStory(overrides: Partial<Timeline> = {}) {
  answerWith(story, 200, overrides);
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
    answerWith({ error: "Story not found" }, 404);
    renderWithProviders(<StoryDetailPage />);
    expect(await screen.findByText(/not found/)).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/stories");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("states a refusal as restricted, without Retry", async () => {
    answerWith({ error: "You do not have access to this resource" }, 403);
    renderWithProviders(<StoryDetailPage />);
    expect(await screen.findByRole("alert", { name: "Restricted to your role" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("offers Retry after a server error and recovers", async () => {
    answerWith({ error: "Temporarily unavailable" }, 500);
    renderWithProviders(<StoryDetailPage />);
    await screen.findByText(/Temporarily unavailable/);
    answerWith(story);
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: story.title, level: 1 })).toBeInTheDocument();
  });

  it("says a Story with no accepted reporting has none, which is not a failed request", async () => {
    answerWith({ ...story, articleCount: 0, articles: [] });
    renderWithProviders(<StoryDetailPage />);
    expect(await screen.findByText("This Story has no accepted reporting yet.")).toBeInTheDocument();
  });

  it("asks the API for the id in the address: the record, who is reading it, and its timeline", async () => {
    renderStory();
    await screen.findByRole("heading", { name: story.title, level: 1 });
    // No analysis is asked for until the identity says whose Lens it is.
    expect(vi.mocked(fetch).mock.calls.map(([input]) => String(input))).toEqual(["/api/v1/stories/s1", "/api/v1/auth/me", "/api/v1/stories/s1/timeline"]);
  });

  it("draws the coverage spectrum and the rater's credit in the rail", async () => {
    renderStory();
    const rail = within(await screen.findByRole("region", { name: "Coverage spectrum" }));
    expect(rail.getByRole("img", { name: /Coverage spectrum: 1 left, 1 centre, 0 right/ })).toBeInTheDocument();
    expect(rail.getByRole("link", { name: "AllSides Media Bias Ratings™" })).toBeInTheDocument();
  });
});

// #64. The timeline's content contract: the Story's accepted reporting ordered
// against the analytical events that happened to it, each point still opening the
// Article behind it — and the two empty screens told apart, since "this Story has no
// datable reporting" and "the request failed" are different facts.
describe("Story detail — the timeline", () => {
  it("orders the reporting against the analysis the Story has been through", async () => {
    renderStory();

    const register = within(await screen.findByRole("region", { name: "Timeline" }));
    const rows = register.getAllByRole("listitem").map((row) => row.textContent);
    expect(rows).toHaveLength(4);
    expect(rows[0]).toContain(article.title);
    expect(rows[1]).toContain("Subsidy timing still unresolved");
    expect(rows[2]).toContain("Evidence frozen");
    expect(rows[3]).toContain("Analysis completed");
    expect(rows[3]).toContain("Student context");
    // Each point still opens the Article behind it — a timeline is a way into the
    // reporting, not a picture of it.
    expect(register.getByRole("link", { name: article.title })).toHaveAttribute("href", "/articles/a1");
    // The hidden radio group is the chart's whole reading for a screen-reader user,
    // so it states what it draws. Chapter 05: the bars are Recharts' and the counts are
    // the tooltip's; the group names the axis in the same words it always did.
    expect(register.getByRole("radiogroup")).toHaveAccessibleName(/across 5 periods/);
  });

  // Item 8: one line, plain — what the chart shows and what picking a bar does. The
  // tone explanation was an internal data-availability fact a reader never asked
  // for, and chapter 05 rebuilt the chart itself.
  it("says in one line what the chart shows and that picking a bar narrows the reading", async () => {
    renderStory();

    const register = within(await screen.findByRole("region", { name: "Timeline" }));
    expect(register.getByText(/Reporting per day/)).toHaveTextContent(/Pick a bar to read one period on its own/);
    expect(register.queryByText(/Tone is not shown/)).not.toBeInTheDocument();
  });

  it("states the wait while the timeline is being assembled", async () => {
    let answer: (value: Response) => void = () => {};
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/timeline")
        ? new Promise<Response>((resolve) => {
            answer = resolve;
          })
        : jsonResponse(story),
    );
    renderWithProviders(<StoryDetailPage />);

    const register = within(await screen.findByRole("region", { name: "Timeline" }));
    expect(register.getByRole("status")).toHaveTextContent(/Assembling this Story's timeline/);
    answer(jsonResponse(timeline));
    expect(await register.findByText("Evidence frozen")).toBeInTheDocument();
  });

  // A merge (#52) moves a Story's members away and repoints its runs, so a Story can
  // hold analytical events with no accepted reporting left. The API puts those on the
  // axis; saying "nothing here" over them would be saying it while holding them.
  it("keeps the analytical events on the axis when no reporting is left under them", async () => {
    renderStory({ points: [], volume: [], from: timeline.events[0].at, to: timeline.events[1].at });

    const register = within(await screen.findByRole("region", { name: "Timeline" }));
    expect(await register.findByText("Evidence frozen")).toBeInTheDocument();
    expect(register.getByText("Analysis completed")).toBeInTheDocument();
    expect(register.queryByText("This Story has no datable reporting yet.")).not.toBeInTheDocument();
    // And no overlay: the volume the API sends for this case is empty, and a ruled box
    // of zero-height bars would state a measurement of nothing.
    expect(register.queryByRole("img")).not.toBeInTheDocument();
  });

  it("distinguishes a Story with no datable reporting from a request that failed", async () => {
    renderStory({ from: null, to: null, points: [], events: [], volume: [] });

    const register = within(await screen.findByRole("region", { name: "Timeline" }));
    expect(await register.findByText("This Story has no datable reporting yet.")).toBeInTheDocument();
    expect(register.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("offers a retry when the timeline itself could not be loaded", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).includes("/timeline")
        ? jsonResponse({ error: "Timeline unavailable" }, 500)
        : jsonResponse(story),
    );
    renderWithProviders(<StoryDetailPage />);

    const register = within(await screen.findByRole("region", { name: "Timeline" }));
    expect(await register.findByRole("alert")).toHaveTextContent("Timeline unavailable");
    expect(register.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    // A failed second request costs the ordering and the events, never the
    // reporting itself: the coverage list is its own section on the record this
    // page already loaded.
    const coverage = within(screen.getByRole("region", { name: "Coverage" }));
    expect(coverage.getByRole("link", { name: article.title })).toHaveAttribute("href", "/articles/a1");
    expect(screen.getByRole("heading", { level: 1, name: story.title })).toBeInTheDocument();
  });

  it("summarises the timeline in the rail and links to the section that carries it", async () => {
    renderStory();

    const summary = within(await screen.findByRole("region", { name: "Timeline summary" }));
    expect(summary.getByRole("link", { name: /Reporting per day/ })).toHaveAttribute("href", "#timeline");
  });});
