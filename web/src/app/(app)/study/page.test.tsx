// First, so the next/navigation stub is registered before the page imports it.
import { renderWithNavigation } from "@/test/navigation";
import { describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import Study from "./page";
import { jsonResponse } from "@/test/renderWithProviders";
import type { Flashcard, StudyDeck } from "@/api/client";

// The reference rendered the page in a MemoryRouter at `route`; here that is the address (`@/test/navigation`).
const renderWithProviders = (ui: ReactElement, options: { route?: string; path?: string } = {}) =>
  renderWithNavigation(ui, { route: "/study", path: "/study", ...options });

const card: Flashcard = {
  id: "card-1",
  question: "What do the outlets agree on?",
  answer: "The pilot line targets production in 2027.",
  claimType: "consensus",
  citations: [
    {
      evidenceId: "A1",
      articleId: "article-1",
      title: "Pilot line targets 2027 output",
      publisherName: "Meridian Wire",
      publishedAt: "2026-01-04T00:00:00Z",
    },
  ],
  storyId: "story-1",
  storyTitle: "Semiconductor alliance moves to fabrication",
  generationRunId: "run-1",
  repetitions: 0,
  easeFactor: 2.5,
  intervalDays: 0,
  dueAt: "2026-03-01T09:30:00Z",
  lastReviewedAt: null,
};

const dueDeck: StudyDeck = { items: [card], dueCount: 1, totalCount: 1, nextDueAt: null };
const student = { id: "student-1", email: "student@tessera.example", role: "student" as const };
const investor = { id: "investor-1", email: "investor@tessera.example", role: "investor" as const };
const allDeck = { cards: [card], page: 1, pageSize: 20, total: 1, totalPages: 1 };

function isIdentityRequest(input: RequestInfo | URL): boolean {
  return String(input).includes("/auth/me");
}

describe("Study flashcards", () => {
  it("refreshes the due prompt and full deck after an edit", async () => {
    let saved = card;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (isIdentityRequest(input)) return jsonResponse(student);
      if (init?.method === "PATCH") {
        saved = { ...card, ...JSON.parse(String(init.body)) };
        return jsonResponse(saved);
      }
      if (String(input).includes("/flashcards/all")) return jsonResponse({ ...allDeck, cards: [saved] });
      return jsonResponse({ ...dueDeck, items: [saved] });
    });
    renderWithProviders(<Study />, { route: "/study", path: "/study" });
    await userEvent.click(await screen.findByRole("button", { name: "Edit flashcard" }));
    await userEvent.clear(screen.getByLabelText("Question"));
    await userEvent.type(screen.getByLabelText("Question"), "When does production start?");
    await userEvent.clear(screen.getByLabelText("Answer"));
    await userEvent.type(screen.getByLabelText("Answer"), "Production starts in 2027.");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getAllByText("When does production start?")).toHaveLength(2));
    await userEvent.click(screen.getByRole("button", { name: "Show answer" }));
    expect(screen.getAllByText("Production starts in 2027.")).toHaveLength(2);
    expect(screen.getAllByRole("link", { name: "Meridian Wire · 4 Jan" })).toHaveLength(2);
  });

  it("renders the shared pending state while the due deck loads", () => {
    vi.mocked(fetch).mockImplementation((input) =>
      isIdentityRequest(input) ? Promise.resolve(jsonResponse(student)) : new Promise(() => {}),
    );

    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(screen.getByRole("status")).toHaveTextContent("Loading your flashcards");
  });

  it("renders the refused state for a non-Student before loading any cards", async () => {
    vi.mocked(fetch).mockImplementation(async (input) => {
      if (isIdentityRequest(input)) return jsonResponse(investor);
      throw new Error(`unexpected request: ${String(input)}`);
    });

    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(await screen.findByRole("alert")).toHaveTextContent("restricted to Students");
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toContain("/auth/me");
  });

  it("renders the shared retryable error state", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      isIdentityRequest(input) ? jsonResponse(student) : jsonResponse({ error: "database unavailable" }, 500),
    );

    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(await screen.findByRole("alert")).toHaveTextContent("database unavailable");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("states how to make a first deck when the Student owns no cards", async () => {
    vi.mocked(fetch).mockImplementation(async (input) =>
      isIdentityRequest(input)
        ? jsonResponse(student)
        : jsonResponse({ items: [], dueCount: 0, totalCount: 0, nextDueAt: null } satisfies StudyDeck),
    );

    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(await screen.findByText(/No flashcards yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Browse Stories" })).toHaveAttribute("href", "/stories");
    expect(screen.getByRole("link", { name: "Brief" })).toHaveAttribute("href", "/briefs");
  });

  it("states when the next card returns when none are due", async () => {
    const nextDueAt = "2026-03-08T09:30:00Z";
    vi.mocked(fetch).mockImplementation(async (input) =>
      isIdentityRequest(input)
        ? jsonResponse(student)
        : jsonResponse({ items: [], dueCount: 0, totalCount: 3, nextDueAt } satisfies StudyDeck),
    );

    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(await screen.findByText(/Nothing due/)).toHaveTextContent("You have 3 cards in hand");
    expect(screen.getByText(new Date(nextDueAt).toLocaleDateString())).toHaveAttribute("datetime", nextDueAt);
  });

  it("keeps the cited answer hidden until recall, then records the outcome", async () => {
    const nextDueAt = "2026-03-02T09:30:00Z";
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (isIdentityRequest(input)) return jsonResponse(student);
      if (init?.method === "POST") return jsonResponse({ ...card, repetitions: 1, intervalDays: 1, dueAt: nextDueAt });
      // The invalidation after review gets the completed session. Before it, the card
      // is due. Fetch calls are sequential at this seam, so the count says which.
      const getCalls = vi
        .mocked(fetch)
        .mock.calls.filter(([url, options]) => String(url).includes("/flashcards") && options?.method !== "POST").length;
      return jsonResponse(
        getCalls === 1 ? dueDeck : { items: [], dueCount: 0, totalCount: 1, nextDueAt },
      );
    });

    const user = userEvent.setup();
    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(await screen.findByText(card.question)).toBeInTheDocument();
    expect(screen.queryByText(card.answer)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show answer" }));

    expect(screen.getByText(card.answer)).toBeInTheDocument();
    const citation = screen.getByRole("link", { name: "Meridian Wire · 4 Jan" });
    expect(citation).toHaveAttribute("href", "/articles/article-1");
    // The evidence id anchors the claim into the frozen set but is never said on screen.
    expect(citation).toHaveAttribute("data-evidence-id", "A1");
    expect(screen.getByRole("link", { name: card.storyTitle })).toHaveAttribute("href", "/stories/story-1");

    await user.click(screen.getByRole("button", { name: "Good" }));

    // The review is answered with the card's new schedule, and the surface says it
    // rather than letting the card vanish (chapter 04 item 4).
    expect(await screen.findByText(/Next in 1 day/)).toHaveTextContent(/cannot return this session/);
    await waitFor(() => expect(screen.getByText(/Nothing due/)).toBeInTheDocument());
    const review = vi
      .mocked(fetch)
      .mock.calls.find(([, options]) => options?.method === "POST");
    expect(review?.[0]).toBe("/api/v1/flashcards/card-1/reviews");
    expect(JSON.parse(String(review?.[1]?.body))).toEqual({ grade: 4 });
  });

  it("browses the full deck with due filters and card actions", async () => {
    vi.mocked(fetch).mockImplementation(async (input) => {
      if (isIdentityRequest(input)) return jsonResponse(student);
      if (String(input).includes("/flashcards/all")) return jsonResponse(allDeck);
      return jsonResponse(dueDeck);
    });

    renderWithProviders(<Study />, { route: "/study", path: "/study" });

    expect(await screen.findByRole("heading", { name: "Your deck" })).toBeInTheDocument();
    expect(screen.getAllByText(card.question)).toHaveLength(2);
    expect(screen.getAllByText("Due now")).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Edit flashcard" }));
    expect(screen.getByDisplayValue(card.question)).toBeInTheDocument();
    expect(screen.getByDisplayValue(card.answer)).toBeInTheDocument();
  });
});
