import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import ArticleDetail from "../pages/ArticleDetail";
import { jsonResponse, renderWithProviders } from "../test/renderWithProviders";

// Chapter 02's check on the rail, at the seam it can be checked at. jsdom lays
// nothing out, so "above 1050px" and "at 1050px" are the same DOM here: what the
// two readings share — both columns present, and the rail after the main content
// in document order — is the contract, and the CSS is what places one beside the
// other above 1050px and stacks them at and below it. That order is also what a
// screen reader gets at every width, which is why the component keeps it rather
// than reordering for wide screens.

const article = {
  id: "a1",
  title: "One Article, two columns",
  url: "https://daily.example/one-article",
  analysisText: "The reporting, held and cleared to show.",
  analysisTextMode: "api_content",
  publishedAt: "2026-09-04T06:00:00Z",
  publisher: { id: "p1", name: "The Daily Example", domain: "daily.example", termsClass: "licensed" },
  publisherLeaning: null,
  story: { id: "s1", slug: "one-article", title: "The Story it belongs to" },
  relatedStories: [],
};

function renderArticle() {
  // An Admin, so the Add-to-a-Brief form never fires its own request: the rail
  // this test reads is the one every role gets, not one role's extras.
  vi.mocked(fetch).mockImplementation((input) => {
    const url = String(input);
    if (url.includes("auth/me"))
      return Promise.resolve(jsonResponse({ id: "u1", email: "admin@tessera.local", role: "admin" }));
    if (url.includes("/api/v1/articles/")) return Promise.resolve(jsonResponse(article));
    return Promise.reject(new Error(`unexpected fetch: ${url}`));
  });
  return renderWithProviders(<ArticleDetail />, { route: "/articles/a1", path: "/articles/:id" });
}

describe("the rail", () => {
  it("holds both columns of a Record page: the reading in the main, the register in the rail", async () => {
    renderArticle();

    const aside = await screen.findByRole("complementary");
    const main = document.querySelector<HTMLElement>(".rail-main");
    expect(main).not.toBeNull();
    expect(within(main!).getByRole("heading", { name: "Analysis text" })).toBeInTheDocument();
    expect(within(aside).getByRole("heading", { name: "Rights and provenance" })).toBeInTheDocument();
  });

  it("follows the main content in document order, which is the order it stacks in below 1050px", async () => {
    renderArticle();

    const aside = await screen.findByRole("complementary");
    const main = document.querySelector(".rail-main")!;
    expect(aside.parentElement).toBe(main.parentElement);
    expect(main.compareDocumentPosition(aside)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});
