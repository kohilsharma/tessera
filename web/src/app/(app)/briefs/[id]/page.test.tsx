// First, so the next/navigation stub is registered before the page imports it.
import { nav, renderWithNavigation } from "@/test/navigation";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import BriefDetailPage from "./page";
import { jsonResponse } from "@/test/renderWithProviders";
import type { BriefDetail } from "@/api/client";

// New in S01-17: the reference had no test for the record page. These hold what a Brief's owner is owed on it: the ledger,
// the Story it is built on, the frozen analysis with its evidence, the refusals, and the two commands.
const publisher = { id: "p1", name: "Meridian Wire", domain: "meridianwire.example" };

const brief: BriefDetail = {
  id: "b1",
  title: "Supply chain watch",
  note: "Tracking packaging capacity.",
  category: "technology",
  articleCapacityLimit: 3,
  coverImageKey: null,
  coverImageUrl: null,
  ownerId: "u1",
  generationRunId: null,
  articleCount: 0,
  createdAt: "2026-01-02T00:00:00Z",
  updatedAt: "2026-01-03T00:00:00Z",
  story: {
    id: "s1", slug: "semiconductor-alliance", title: "Semiconductor alliance moves to fabrication", summary: "A summary of the Story.",
    category: "technology", firstSeenAt: "2026-01-02T00:00:00Z", lastSeenAt: "2026-01-09T00:00:00Z", lastUpdatedAt: "2026-01-08T00:00:00Z",
    articleCount: 1, coverageSpectrum: { left: 1, centre: 0, right: 0, unrated: 0, total: 1, blindspot: null },
  },
  analysis: null,
};

const withAnalysis: BriefDetail = {
  ...brief,
  generationRunId: "g1",
  articleCount: 3,
  analysis: {
    id: "g1", storyId: "s1", lens: "student_context", promptVersion: "2026-09-01", status: "completed", failureCode: null,
    articleCount: 1, distinctPublisherCount: 1,
    evidence: [{
      evidenceId: "A1", articleId: "a1", title: "Pilot line targets 2027 output", url: "https://meridianwire.example/pilot",
      publishedAt: "2026-01-04T00:00:00Z", publisher, sourceRank: 1, selectionReason: "earliest_reporting", excerpt: "The pilot line is scheduled for 2027.",
    }],
    claims: [{ id: "c1", claimType: "consensus", text: "Both outlets report a 2027 pilot target.", citations: ["A1"], citationSides: null }],
    completedAt: "2026-01-10T00:00:00Z",
  },
};

function renderDetail() {
  return renderWithNavigation(<BriefDetailPage />, { route: "/briefs/b1", path: "/briefs/:id" });
}

beforeEach(() => {
  URL.createObjectURL = () => "blob:cover";
  URL.revokeObjectURL = () => {};
});

describe("Brief record", () => {
  it("states the owner, the ledger facts and the Story the Brief is built on", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(brief));
    renderDetail();

    expect(await screen.findByRole("heading", { level: 1, name: "Supply chain watch" })).toBeInTheDocument();
    expect(screen.getByText("Tracking packaging capacity.")).toBeInTheDocument();
    const ledger = screen.getByRole("heading", { level: 2, name: "Ledger" }).closest("section")!;
    expect(within(ledger).getByText("You")).toBeInTheDocument();
    expect(within(ledger).getByText("0/3 evidence rows")).toBeInTheDocument();
    const story = screen.getByRole("heading", { level: 2, name: "Story" }).closest("section")!;
    expect(within(story).getAllByRole("link", { name: /Semiconductor alliance moves to fabrication|read its record/ }).map((a) => a.getAttribute("href")))
      .toEqual(["/stories/s1", "/stories/s1"]);
    expect(within(story).getByText("A summary of the Story.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Edit Brief" })).toHaveAttribute("href", "/briefs/b1/edit");
  });

  it("says plainly that a Brief made by hand holds no analysis", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(brief));
    renderDetail();

    const section = (await screen.findByRole("heading", { level: 2, name: "Saved analysis" })).closest("section")!;
    expect(within(section).getByText(/This Brief holds no saved analysis/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make flashcards" })).not.toBeInTheDocument();
  });

  it("renders the frozen analysis with its claims and opens a citation's frozen excerpt", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(withAnalysis));
    renderDetail();

    expect(await screen.findByText("Both outlets report a 2027 pilot target.")).toBeInTheDocument();
    expect(screen.getByText(/These claims stay as they are while the reporting develops/)).toBeInTheDocument();
    expect(screen.getByText("3/3 evidence rows · full")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Meridian Wire/ }));
    expect(await screen.findByText("The pilot line is scheduled for 2027.")).toBeInTheDocument();
    // The excerpt is the frozen row's: no request went to the live Article.
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/articles"))).toEqual([]);
  });

  it("makes Flashcards from the saved run and opens Study", async () => {
    vi.mocked(fetch).mockImplementation(async (url, init) => {
      if (String(url).includes("/auth/me")) return jsonResponse({ id: "u1", role: "student" });
      if (init?.method === "POST") return jsonResponse({ generationRunId: "g1", storyId: "s1", storyTitle: brief.story.title, cards: [] }, 201);
      return jsonResponse(withAnalysis);
    });
    renderDetail();

    const command = await screen.findByRole("button", { name: "Make flashcards" });
    expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
    await userEvent.click(command);

    await waitFor(() => expect(nav.pathname).toBe("/study"));
    const posts = vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === "POST");
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe("/api/v1/flashcards");
    expect(JSON.parse(String(posts[0][1]?.body))).toEqual({ generationRunId: withAnalysis.analysis!.id });
  });

  it("disables the saved analysis command while making Flashcards and stays on the Brief", async () => {
    vi.mocked(fetch).mockImplementation(async (url, init) => {
      if (String(url).includes("/auth/me")) return jsonResponse({ id: "u1", role: "student" });
      if (init?.method === "POST") return new Promise<Response>(() => {});
      return jsonResponse(withAnalysis);
    });
    renderDetail();

    await userEvent.click(await screen.findByRole("button", { name: "Make flashcards" }));

    expect(await screen.findByRole("button", { name: "Making flashcards…" })).toBeDisabled();
    expect(nav.pathname).toBe("/briefs/b1");
  });

  it("states a saved analysis Flashcard failure and lets the Student retry", async () => {
    const make = vi.fn().mockResolvedValueOnce(jsonResponse({ error: "Provider is down" }, 502))
      .mockResolvedValueOnce(jsonResponse({ generationRunId: "g1", storyId: "s1", storyTitle: brief.story.title, cards: [] }, 201));
    vi.mocked(fetch).mockImplementation(async (url, init) => {
      if (String(url).includes("/auth/me")) return jsonResponse({ id: "u1", role: "student" });
      if (init?.method === "POST") return make();
      return jsonResponse(withAnalysis);
    });
    renderDetail();

    await userEvent.click(await screen.findByRole("button", { name: "Make flashcards" }));

    expect(await screen.findByText("Could not make flashcards: Provider is down")).toHaveClass("state-error");
    expect(screen.getByRole("button", { name: "Make flashcards" })).toBeEnabled();
    expect(nav.pathname).toBe("/briefs/b1");
    await userEvent.click(screen.getByRole("button", { name: "Make flashcards" }));
    await waitFor(() => expect(nav.pathname).toBe("/study"));
  });

  it("says another owner's Brief is restricted, in the server's words", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "You do not have access to this Brief" }, 403));
    renderDetail();

    expect(await screen.findByRole("alert", { name: /Restricted/ })).toHaveTextContent("You do not have access to this Brief");
  });

  it("says a Brief that is gone is not found, with the way back", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Brief not found" }, 404));
    renderDetail();

    expect(await screen.findByText("Brief not found.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to My Briefs" })).toHaveAttribute("href", "/briefs");
  });

  it("states a failed load with a working retry", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ error: "Database is down" }, 500)).mockResolvedValueOnce(jsonResponse(brief));
    renderDetail();

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this Brief: Database is down");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Supply chain watch" })).toBeInTheDocument();
  });

  it("deletes the Brief and returns to the list", async () => {
    vi.mocked(fetch).mockImplementation(async (_url, init) => (init?.method === "DELETE" ? ({ ok: true, status: 204 } as Response) : jsonResponse(brief)));
    renderDetail();

    await userEvent.click(await screen.findByRole("button", { name: "Delete Brief" }));

    await waitFor(() => expect(nav.pathname).toBe("/briefs"));
    expect(vi.mocked(fetch).mock.calls.some(([url, init]) => url === "/api/v1/briefs/b1" && init?.method === "DELETE")).toBe(true);
  });

  it("states a failed delete and stays on the record", async () => {
    vi.mocked(fetch).mockImplementation(async (_url, init) => (init?.method === "DELETE" ? jsonResponse({ error: "Nope" }, 500) : jsonResponse(brief)));
    renderDetail();

    await userEvent.click(await screen.findByRole("button", { name: "Delete Brief" }));

    expect(await screen.findByText(/Could not delete this Brief: Nope/)).toBeInTheDocument();
    expect(nav.pathname).toBe("/briefs/b1");
  });

  it("uploads a replacement cover as multipart and reloads the record", async () => {
    vi.mocked(fetch).mockImplementation(async (_url, init) => jsonResponse(init?.method === "POST" ? { ...brief, coverImageKey: "k.png" } : brief));
    renderDetail();

    await userEvent.upload(await screen.findByLabelText("Add a cover image"), new File(["x"], "cover.png", { type: "image/png" }));

    await waitFor(() => {
      const upload = vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/v1/briefs/b1/cover-image");
      expect(upload![1]!.method).toBe("POST");
      expect((upload![1]!.body as FormData).get("coverImage")).toBeInstanceOf(File);
    });
    // The record is read again after the upload, so the new cover shows.
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/briefs/b1").length).toBe(2));
  });

  it("states a failed upload in the server's words", async () => {
    vi.mocked(fetch).mockImplementation(async (_url, init) =>
      init?.method === "POST" ? jsonResponse({ error: "coverImage must be a JPEG, PNG, or WEBP image" }, 422) : jsonResponse(brief));
    renderDetail();

    await userEvent.upload(await screen.findByLabelText("Add a cover image"), new File(["x"], "cover.png", { type: "image/png" }));

    expect(await screen.findByText(/Could not upload this cover image: coverImage must be a JPEG, PNG, or WEBP image/)).toBeInTheDocument();
  });
});
