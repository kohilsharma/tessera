import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoryDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import type { StoryAnalysis, UserRole } from "@/api/client";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "s1" }),
  useRouter: () => ({ push, replace: push }),
  usePathname: () => "/stories/s1",
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => vi.clearAllMocks());

// Ported from the analysis cases in frontend/src/pages/records.test.tsx (S01-10, #129).

const publisher = { id: "p1", name: "Meridian Wire", domain: "meridianwire.example" };
const ledger = { id: "p2", name: "Harbour Ledger", domain: "harbourledger.example" };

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
  studentPanel: { collectionCount: 2 },
};

const analysis: StoryAnalysis = {
  id: "g1",
  storyId: "s1",
  lens: "student_context",
  promptVersion: "2026-09-01",
  status: "completed",
  failureCode: null,
  articleCount: 2,
  distinctPublisherCount: 2,
  evidence: [
    {
      evidenceId: "A1", articleId: "a1", title: "Pilot line targets 2027 output", url: "https://meridianwire.example/pilot",
      publishedAt: "2026-01-04T00:00:00Z", publisher, sourceRank: 1, selectionReason: "earliest_reporting",
      excerpt: "The pilot line is scheduled for 2027.",
    },
    {
      evidenceId: "A2", articleId: "a2", title: "Subsidy timing still unresolved", url: "https://ledger.example/subsidy",
      publishedAt: "2026-01-04T00:00:00Z", publisher: ledger, sourceRank: 2, selectionReason: "latest_reporting", excerpt: null,
    },
  ],
  claims: [
    { id: "c1", claimType: "consensus", text: "Both outlets report a 2027 pilot target.", citations: ["A1", "A2"], citationSides: null },
    { id: "c2", claimType: "student_context", text: "A pilot line proves a process before volume.", citations: ["A1"], citationSides: null },
  ],
  completedAt: "2026-01-10T00:00:00Z",
  reused: false,
};

const investorAnalysis: StoryAnalysis = {
  ...analysis,
  lens: "investor_implication",
  claims: [
    { id: "c1", claimType: "consensus", text: "Both outlets report a 2027 pilot target.", citations: ["A1", "A2"], citationSides: null },
    { id: "c2", claimType: "source_specific", text: "Only one outlet names the subsidy deadline.", citations: ["A2"], citationSides: null },
    {
      id: "c3", claimType: "contradiction", text: "The subsidy is signed.", citations: ["A1", "A2"],
      citationSides: [{ relationship: "supports", citations: ["A1"] }, { relationship: "contradicts", citations: ["A2"] }],
    },
    { id: "c4", claimType: "investor_implication", text: "Unresolved subsidy timing keeps the capital plan provisional.", citations: ["A2"], citationSides: null },
  ],
};

/** Serves the Story, the caller's identity, and `answer` for the analysis read; returns the analysis URLs asked for. */
function render(role: UserRole, answer: unknown | (() => Promise<Response>), post?: () => Promise<Response>, flashcards?: () => Promise<Response>) {
  const asked: string[] = [];
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.includes("/auth/me")) return jsonResponse({ id: "u1", email: "u@b.c", role, colorMode: "light", active: true });
    if (url.includes("/timeline")) return jsonResponse({ from: null, to: null, granularity: "day", points: [], events: [], volume: [] });
    if (url === "/api/v1/flashcards" && init?.method === "POST") return flashcards!();
    if (url.includes("/analysis") && init?.method === "POST") return post!();
    if (url.includes("/analysis")) {
      asked.push(url);
      return typeof answer === "function" ? (answer as () => Promise<Response>)() : jsonResponse(answer);
    }
    return jsonResponse(story);
  });
  renderWithProviders(<StoryDetailPage />);
  return asked;
}

const groupHeadings = () =>
  screen
    .getAllByText(/^(Where the reporting agrees|Where it disagrees|Reported by one outlet only|Context|Investor implication)$/)
    .map((heading) => heading.textContent);

describe("Story detail: analysis-born Flashcards", () => {
  const deck = { generationRunId: analysis.id, storyId: story.id, storyTitle: story.title, cards: [] };
  const posts = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === "POST");

  it("makes cards from the desk's displayed run and confirms without leaving the Story", async () => {
    render("student", analysis, undefined, async () => jsonResponse(deck, 201));

    const panel = await screen.findByRole("region", { name: "Student panel" });
    expect(screen.getByRole("heading", { name: "Your desk" })).toBeInTheDocument();
    expect(within(panel).getByRole("heading", { name: "Study this Story" })).toBeInTheDocument();
    expect(within(panel).getByText("2 Briefs saved")).toBeInTheDocument();
    const command = await within(panel).findByRole("button", { name: "Make flashcards" });
    expect(posts()).toHaveLength(0);
    await userEvent.click(command);

    expect(await within(panel).findByRole("status")).toHaveTextContent("Cards added to your deck.");
    expect(posts()).toHaveLength(1);
    expect(posts()[0][0]).toBe("/api/v1/flashcards");
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ generationRunId: analysis.id });
    expect(push).not.toHaveBeenCalled();
  });

  it("disables the desk command while cards are being made", async () => {
    render("student", analysis, undefined, () => new Promise<Response>(() => {}));

    const panel = await screen.findByRole("region", { name: "Student panel" });
    await userEvent.click(await within(panel).findByRole("button", { name: "Make flashcards" }));

    expect(await within(panel).findByRole("button", { name: "Making cards…" })).toBeDisabled();
    expect(within(panel).queryByRole("status")).not.toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("states a desk failure and allows another try without navigating", async () => {
    const make = vi.fn().mockResolvedValueOnce(jsonResponse({ error: "Provider is down" }, 502)).mockResolvedValueOnce(jsonResponse(deck, 201));
    render("student", analysis, undefined, make);

    const panel = await screen.findByRole("region", { name: "Student panel" });
    await userEvent.click(await within(panel).findByRole("button", { name: "Make flashcards" }));

    expect(await within(panel).findByRole("alert")).toHaveTextContent("Could not make flashcards: Provider is down");
    expect(within(panel).getByRole("button", { name: "Make flashcards" })).toBeEnabled();
    expect(within(panel).queryByRole("status")).not.toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Make flashcards" }));
    expect(await within(panel).findByRole("status")).toHaveTextContent("Cards added to your deck.");
    expect(within(panel).queryByRole("alert")).not.toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("makes cards from the shared analysis command and opens Study", async () => {
    render("student", analysis, undefined, async () => jsonResponse(deck, 201));

    const section = (await screen.findByRole("heading", { name: "Analysis" })).closest("section")!;
    await userEvent.click(await within(section).findByRole("button", { name: "Make flashcards" }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/study"));
    expect(posts()).toHaveLength(1);
    expect(posts()[0][0]).toBe("/api/v1/flashcards");
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ generationRunId: analysis.id });
  });

  it.each(["investor", "admin"] as const)("offers neither Student command to an %s", async (role) => {
    render(role, analysis);

    await screen.findByText(analysis.claims[0].text);
    expect(screen.queryByRole("heading", { name: "Your desk" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Student panel" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make flashcards" })).not.toBeInTheDocument();
  });

  it.each([
    ["absent", null],
    ["failed", { ...analysis, status: "failed", failureCode: "provider_error", claims: [] }],
  ])("offers no Flashcard command when the analysis is %s", async (_state, answer) => {
    render("student", answer);

    const panel = await screen.findByRole("region", { name: "Student panel" });
    expect(within(panel).getByText("Request an analysis below to make cited Flashcards or save this Story in a Brief.")).toBeInTheDocument();
    await screen.findByRole("button", { name: answer ? "Try again" : "Request analysis" });
    expect(screen.queryByRole("button", { name: "Make flashcards" })).not.toBeInTheDocument();
    expect(posts()).toHaveLength(0);
  });
});

describe("Story detail: the analysis it already holds", () => {
  it("reads an existing analysis on render, for the caller's role and no Lens of their own", async () => {
    const asked = render("student", analysis);

    expect(await screen.findByText(analysis.claims[0].text)).toBeInTheDocument();
    expect(asked).toEqual(["/api/v1/stories/s1/analysis"]);
    expect(screen.queryByLabelText("Lens")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Analysis" })).toBeInTheDocument();
  });

  it("groups claims by kind and says what the analysis was written from", async () => {
    render("student", analysis);

    await screen.findByText(analysis.claims[0].text);
    expect(groupHeadings()).toEqual(["Where the reporting agrees", "Context"]);
    expect(screen.getByText(/2 Articles across 2 publishers/)).toBeInTheDocument();
    expect(screen.queryByText(/Cited to/)).not.toBeInTheDocument();
  });

  it("opens each citation's frozen excerpt without fetching the live Article", async () => {
    render("student", analysis);

    const claim = (await screen.findByText(analysis.claims[0].text)).closest("li")!;
    const [first, second] = within(claim).getAllByRole("button");
    expect(first).toHaveTextContent(/^Meridian Wire · 4 Jan$/);
    expect(first).toHaveAttribute("data-evidence-id", "A1");
    expect(second).toHaveTextContent(/^Harbour Ledger · 4 Jan$/);
    expect(second).toHaveAttribute("data-evidence-id", "A2");
    expect(screen.queryByText(/\bA1\b/)).not.toBeInTheDocument();
    await userEvent.click(first);
    const evidence = await screen.findByRole("dialog");
    expect(within(evidence).getByRole("heading", { name: analysis.evidence[0].title })).toHaveFocus();
    expect(within(evidence).getByText(analysis.evidence[0].excerpt!)).toBeInTheDocument();
    expect(within(evidence).getByRole("link", { name: "Open Article" })).toHaveAttribute("href", "/articles/a1");
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/articles/"))).toBe(false);
    await userEvent.keyboard("{Escape}");
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(first).toHaveFocus();
    await userEvent.click(second);
    expect(await screen.findByText("This Publisher's Terms Class does not permit serving the frozen excerpt.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Close evidence" }));
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("does not draw a citation that resolves to nothing in the frozen evidence", async () => {
    render("student", {
      ...analysis,
      claims: [{ id: "c1", claimType: "consensus", text: "Cites one real and one missing id.", citations: ["A1", "A9"], citationSides: null }],
    });

    const claim = (await screen.findByText("Cites one real and one missing id.")).closest("li")!;
    const links = within(claim).getAllByRole("button");
    expect(links.map((link) => link.getAttribute("data-evidence-id"))).toEqual(["A1"]);
  });

  it("says plainly when the analysis holds no claim that could be cited", async () => {
    render("student", { ...analysis, claims: [] });

    expect(await screen.findByText("This analysis produced no claims that could be cited.")).toBeInTheDocument();
  });

  it("explains the analysis when there is none yet, and shows no claims", async () => {
    render("student", null);

    expect(await screen.findByText(/An analysis compares how these outlets reported this story/)).toBeInTheDocument();
    expect(screen.queryByText("Where the reporting agrees")).not.toBeInTheDocument();
  });

  it("states a failed read as an error, in its own words", async () => {
    render("student", async () => jsonResponse({ error: "Analysis is down" }, 500));

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this Story's existing analysis: Analysis is down");
  });
});

describe("Story detail: the Lens", () => {
  it("asks an Admin which Lens they are reading through, and reads the one chosen", async () => {
    const asked = render("admin", null);

    const lens = await screen.findByLabelText("Lens");
    expect(lens).toHaveValue("student_context");
    expect(asked).toEqual(["/api/v1/stories/s1/analysis?lens=student_context"]);
    await userEvent.selectOptions(lens, "investor_implication");
    await vi.waitFor(() => expect(asked).toContain("/api/v1/stories/s1/analysis?lens=investor_implication"));
  });

  it("waits for the identity before asking for an analysis, so an Admin never asks without a Lens", async () => {
    const asked = render("admin", null);

    await screen.findByLabelText("Lens");
    expect(asked.every((url) => url.includes("lens="))).toBe(true);
  });
});

describe("Story detail: the Investor reading", () => {
  it("reads the agreement axis first and single-source reporting last", async () => {
    render("investor", investorAnalysis);

    await screen.findByText(investorAnalysis.claims[0].text);
    expect(groupHeadings()).toEqual(["Where the reporting agrees", "Where it disagrees", "Investor implication", "Reported by one outlet only"]);
  });

  it("shows both sides of a disagreement, each with its Publisher and a citation to open", async () => {
    render("investor", investorAnalysis);

    const claim = (await screen.findByText(investorAnalysis.claims[2].text)).closest("li")!;
    expect(within(claim).getByText("Supports")).toBeInTheDocument();
    expect(within(claim).getByText("Contradicts")).toBeInTheDocument();
    expect(within(claim).getByText("Meridian Wire")).toBeInTheDocument();
    expect(within(claim).getByText("Harbour Ledger")).toBeInTheDocument();
    const a1 = within(claim).getByRole("button", { name: /Pilot line targets 2027 output/ });
    expect(a1).toHaveAttribute("data-evidence-id", "A1");
    await userEvent.click(a1);
    expect(await screen.findByText(analysis.evidence[0].excerpt!)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Close evidence" }));
    await userEvent.click(within(claim).getByRole("button", { name: /Subsidy timing still unresolved/ }));
    expect(await screen.findByText("This Publisher's Terms Class does not permit serving the frozen excerpt.")).toBeInTheDocument();
  });

  it("says an earlier contradiction did not record its sides, and still cites it", async () => {
    render("investor", {
      ...investorAnalysis,
      claims: [{ ...investorAnalysis.claims[2], citationSides: null }],
    });

    const claim = (await screen.findByText("The subsidy is signed.")).closest("li")!;
    expect(within(claim).getByText("This earlier analysis did not record which citation was on each side")).toBeInTheDocument();
    expect(within(claim).getAllByRole("button")).toHaveLength(2);
  });

  it("counts an agreement in newsrooms, and says why the count means that", async () => {
    render("investor", investorAnalysis);

    const agreed = (await screen.findByText(investorAnalysis.claims[0].text)).closest("li")!;
    expect(within(agreed).getByText("Cited to 2 of 2 publishers in the evidence")).toBeInTheDocument();
    expect(screen.getByText(/counted once when this evidence was frozen/)).toBeInTheDocument();
  });

  it("says a disagreement is absent rather than leaving the axis out", async () => {
    render("investor", { ...investorAnalysis, claims: investorAnalysis.claims.filter((claim) => claim.claimType !== "contradiction") });

    expect(await screen.findByText("Where it disagrees")).toBeInTheDocument();
    expect(screen.getByText(/No disagreement between these outlets is recorded/)).toBeInTheDocument();
  });
});

describe("Story detail: requesting an analysis", () => {
  const posts = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === "POST");

  it("asks only when the reader presses the command, then shows what came back", async () => {
    render("student", null, async () => jsonResponse(analysis));

    const command = await screen.findByRole("button", { name: "Request analysis" });
    expect(posts()).toHaveLength(0);
    await userEvent.click(command);

    expect(await screen.findByText(analysis.claims[0].text)).toBeInTheDocument();
    expect(posts()).toHaveLength(1);
    expect(String(posts()[0][0])).toBe("/api/v1/stories/s1/analysis");
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({});
    expect(screen.queryByRole("button", { name: "Request analysis" })).not.toBeInTheDocument();
    expect(screen.queryByText(/was reused/)).not.toBeInTheDocument();
  });

  it("says what is happening while the provider works", async () => {
    render("student", null, () => new Promise<Response>(() => {}));

    await userEvent.click(await screen.findByRole("button", { name: "Request analysis" }));

    expect(await screen.findByText("Selecting evidence and writing claims…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Analysing…" })).toBeDisabled();
  });

  it("says when the analysis was reused rather than regenerated", async () => {
    render("student", null, async () => jsonResponse({ ...analysis, reused: true }));

    await userEvent.click(await screen.findByRole("button", { name: "Request analysis" }));

    expect(await screen.findByText("This analysis was reused; it was not regenerated.")).toBeInTheDocument();
  });

  it("states a refusal in the server's own words and offers another try", async () => {
    render("student", null, async () => jsonResponse({ error: "This Story is awaiting review" }, 422));

    await userEvent.click(await screen.findByRole("button", { name: "Request analysis" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not analyse this Story: This Story is awaiting review");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("states a failed run by its code and shows no claims", async () => {
    render("student", null, async () =>
      jsonResponse({ ...analysis, status: "failed", failureCode: "invalid_citations", claims: [], reused: false }),
    );

    await userEvent.click(await screen.findByRole("button", { name: "Request analysis" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/This analysis is unavailable\..*traced back/);
    expect(screen.queryByText("Where the reporting agrees")).not.toBeInTheDocument();
  });

  it("sends an Admin's chosen Lens", async () => {
    render("admin", null, async () => jsonResponse({ ...investorAnalysis, reused: false }));

    await userEvent.selectOptions(await screen.findByLabelText("Lens"), "investor_implication");
    await userEvent.click(screen.getByRole("button", { name: "Request analysis" }));

    expect(await screen.findByText(investorAnalysis.claims[3].text)).toBeInTheDocument();
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ lens: "investor_implication" });
  });
});

describe("Story detail: saving the analysis into a Brief (S01-17)", () => {
  const existing = {
    id: "b9", title: "Supply chain watch", note: null, category: "technology", articleCapacityLimit: 20, coverImageKey: null, coverImageUrl: null,
    story: { id: "s1", slug: "x", title: "x" }, generationRunId: null, ownerId: "u1", articleCount: 3, createdAt: "2026-01-02T00:00:00Z", updatedAt: "2026-01-02T00:00:00Z",
  };

  /** Like `render`, plus the caller's Briefs and what a save answers. */
  function renderSaving(role: UserRole, sent: { url: string; method?: string; body?: unknown }[]) {
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/auth/me")) return jsonResponse({ id: "u1", email: "u@b.c", role, colorMode: "light", active: true });
      if (url.includes("/timeline")) return jsonResponse({ from: null, to: null, granularity: "day", points: [], events: [], volume: [] });
      if (url.includes("/api/v1/briefs")) {
        if (init?.method) {
          sent.push({ url, method: init.method, body: JSON.parse(String(init.body)) });
          return jsonResponse({ ...existing, id: "b-saved" }, init.method === "POST" ? 201 : 200);
        }
        return jsonResponse({ items: [existing], page: 1, pageSize: 50, total: 1, totalPages: 1 });
      }
      if (url.includes("/analysis")) return jsonResponse(analysis);
      return jsonResponse(story);
    });
    renderWithProviders(<StoryDetailPage />);
  }

  it("saves the analysis as a new Brief and opens it", async () => {
    const sent: { url: string; method?: string; body?: unknown }[] = [];
    renderSaving("student", sent);

    await userEvent.click(await screen.findByRole("button", { name: "Save analysis" }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/briefs/b-saved"));
    expect(sent).toEqual([{ url: "/api/v1/briefs", method: "POST", body: { generationRunId: "g1" } }]);
  });

  it("freezes the analysis into the Brief the reader picked, by PATCH", async () => {
    const sent: { url: string; method?: string; body?: unknown }[] = [];
    renderSaving("investor", sent);

    await userEvent.click(await screen.findByRole("combobox", { name: "Save analysis to" }));
    await userEvent.click(await screen.findByRole("option", { name: "Supply chain watch (3/20)" }));
    await userEvent.click(screen.getByRole("button", { name: "Save analysis" }));

    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/briefs/b-saved"));
    expect(sent).toEqual([{ url: "/api/v1/briefs/b9", method: "PATCH", body: { generationRunId: "g1" } }]);
  });

  it("offers an Admin no command that the API would refuse", async () => {
    renderSaving("admin", []);

    expect(await screen.findByText(analysis.claims[0].text)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save analysis" })).not.toBeInTheDocument();
  });
});
