import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ArticleDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import type { ArticleDetail as ArticleRecord } from "@/api/client";

vi.mock("next/navigation", () => ({ useParams: () => ({ id: "a1" }) }));

beforeEach(() => vi.clearAllMocks());

const publisher = { id: "p1", name: "Meridian Wire", domain: "meridianwire.example" };
const story = { slug: "semiconductor-alliance", title: "Semiconductor alliance moves to fabrication" };
const article = {
  id: "a1",
  title: "Pilot line targets 2027 output",
  url: "https://meridianwire.example/pilot-line",
  publishedAt: "2026-01-04T00:00:00Z",
  analysisTextMode: "feed_excerpt" as const,
  publisher,
};

// Chapter 04 item 9: the detail record carries the Publisher's rights class and the related Stories, because
// the rights copy names the actual values. The fixture Publisher is unrated, the common case (#85).
const articleRecord: ArticleRecord = {
  ...article,
  analysisText: "The pilot line is scheduled for 2027.",
  publisher: { ...publisher, termsClass: "licensed" as const },
  publisherLeaning: null,
  story: { id: "s1", slug: story.slug, title: story.title },
  relatedStories: [{ id: "s2", slug: "grid-watch", title: "Grid watch" }],
};

const allSidesRating: NonNullable<ArticleRecord["publisherLeaning"]> = {
  rating: "lean_left",
  label: "Lean Left",
  band: "left",
  source: {
    name: "AllSides",
    attribution: "AllSides Media Bias Ratings™. AllSides Technologies, Inc. Retrieved September 2026.",
    url: "https://www.allsides.com/media-bias/media-bias-ratings",
    licence: "CC BY-NC 4.0",
    licenceUrl: "https://creativecommons.org/licenses/by-nc/4.0/",
  },
};

function renderArticle(overrides: Partial<ArticleRecord> = {}) {
  vi.mocked(fetch).mockResolvedValue(jsonResponse({ ...articleRecord, ...overrides }));
  return renderWithProviders(<ArticleDetailPage />);
}

describe("Article detail — absence, refusal, retry", () => {
  it("states absence without offering Retry, and links back to the index", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Article not found" }, 404));
    renderWithProviders(<ArticleDetailPage />);
    expect(await screen.findByText(/not found/)).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/articles");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("states a refusal as restricted, without Retry", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "You do not have access to this resource" }, 403));
    renderWithProviders(<ArticleDetailPage />);
    expect(await screen.findByRole("alert", { name: "Restricted to your role" })).toHaveTextContent("You do not have access");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("recovers an Article after a transient failure through Retry", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ error: "Temporarily unavailable" }, 500));
    renderWithProviders(<ArticleDetailPage />);
    await screen.findByText(/Temporarily unavailable/);
    vi.mocked(fetch).mockResolvedValue(jsonResponse(articleRecord));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: article.title, level: 1 })).toBeInTheDocument();
  });

  it("asks the API for the id in the address", async () => {
    renderArticle();
    await screen.findByRole("heading", { name: article.title, level: 1 });
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe("/api/v1/articles/a1");
  });
});

describe("Article detail — the record's own terms", () => {
  it("states its Analysis Text Mode in words, not as the raw mode", async () => {
    renderArticle();

    expect(await screen.findByText("Feed excerpt")).toBeInTheDocument();
    expect(screen.queryByText("feed_excerpt")).not.toBeInTheDocument();
    expect(
      screen.getByText(/Tessera holds the headline and excerpt Meridian Wire's feed supplied/),
    ).toBeInTheDocument();
  });

  it("says the body it is showing is cleared, naming the Publisher and its class, and links the original", async () => {
    renderArticle();

    expect(
      await screen.findByText(
        /Meridian Wire is classed licensed in Tessera's records, which clears this text to show/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/never redistributed or republished/)).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: `Read the original at ${publisher.domain}` }),
    ).toHaveAttribute("href", article.url);
  });

  it("says the text is withheld, naming the class that withheld it", async () => {
    renderArticle({
      analysisText: null,
      analysisTextMode: "licensed_full_text",
      publisher: { ...publisher, termsClass: "internal_only" },
    });

    expect(
      await screen.findByText(
        /Meridian Wire is classed internal only in Tessera's records, which does not clear this text to show/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/terms class \(internal only\)/)).toBeInTheDocument();
    expect(screen.getByText("Licensed full text")).toBeInTheDocument();
  });

  // #79: the rung Extraction produces is served now that a Publisher defaults to
  // `licensed` (ADR-0032), and no API ever served it — the old label said one did.
  it("names an extracted body as extracted rather than as API content", async () => {
    renderArticle({ analysisTextMode: "api_content" });

    expect(await screen.findByText("Extracted text")).toBeInTheDocument();
    expect(screen.queryByText(/API content/)).not.toBeInTheDocument();
    expect(screen.getByText(/extraction read from Meridian Wire's own page/)).toBeInTheDocument();
  });

  it("states when an Article has metadata but no analysable text", async () => {
    renderArticle({ analysisText: null, analysisTextMode: "metadata_only" });

    expect(await screen.findByText("Metadata only")).toBeInTheDocument();
    expect(screen.getByText(/No article text exists here to read/)).toBeInTheDocument();
    expect(screen.getByText(/Tessera holds no article text for this/)).toBeInTheDocument();
    expect(screen.getByText(/No article body is held to show either way/)).toBeInTheDocument();
    expect(screen.queryByText(/stays inside Tessera for analysis/)).not.toBeInTheDocument();
  });

  // Item 9's own check: a test per text mode, asserting the copy differs and
  // names the mode — the complaint was that the branches read as boilerplate,
  // and the fix is that each says what the record actually says.
  it("says a different thing per text mode, each naming its mode's own facts", async () => {
    const expected: Partial<Record<ArticleRecord["analysisTextMode"], RegExp>> = {
      metadata_only: /Tessera holds no article text for this/,
      feed_excerpt: /headline and excerpt Meridian Wire's feed supplied/,
      api_content: /extraction read from Meridian Wire's own page/,
      licensed_full_text: /full article text Meridian Wire supplied under licence/,
      manual_fixture: /seeded demonstration text/,
    };
    const held: string[] = [];
    for (const mode of Object.keys(expected) as ArticleRecord["analysisTextMode"][]) {
      const { unmount } = renderArticle({
        analysisTextMode: mode,
        analysisText: mode === "metadata_only" ? null : "Some body.",
      });
      const register = within(await screen.findByRole("region", { name: "Rights and provenance" }));
      const sentence = register.getByText(/^Tessera holds/).textContent;
      expect(sentence).toMatch(expected[mode]!);
      held.push(sentence!);
      unmount();
    }
    // Five modes, five different sentences: no branch is a copy of another.
    expect(new Set(held).size).toBe(5);
  });

  it("shows a mode it does not describe rather than throwing on it", async () => {
    // The union is the backend's, and it can grow: a mode this page has no words
    // for is still a fact about the record, so it appears instead of blanking it.
    renderArticle({ analysisTextMode: "syndicated_wire" as ArticleRecord["analysisTextMode"] });

    expect(await screen.findByText("syndicated_wire")).toBeInTheDocument();
    expect(screen.getByText(/mode this page does not yet describe/)).toBeInTheDocument();
  });

  // Item 9: the one line the plan asks for by name — the body is the publisher's
  // own, not generated, on a page whose every other paragraph is.
  it("says the text shown is the Publisher's own, not something Tessera generated", async () => {
    renderArticle();

    expect(
      await screen.findByText(/Meridian Wire's own reporting as Tessera holds it/),
    ).toBeInTheDocument();
    expect(screen.getByText(/never the article text itself/)).toBeInTheDocument();
  });

  it("lists the related Stories the Publisher also covers, each opening its record", async () => {
    renderArticle();

    const related = within(await screen.findByRole("region", { name: "Related stories" }));
    expect(related.getByRole("link", { name: "Grid watch" })).toHaveAttribute("href", "/stories/s2");
  });

  it("states it plainly when the Publisher covers no other Story", async () => {
    renderArticle({ relatedStories: [] });

    const related = await screen.findByRole("region", { name: "Related stories" });
    expect(related).toHaveTextContent(/No other Story carries this Publisher's accepted reporting/);
  });

  // #85 / ADR-0035. The whole justification for showing a leaning is that it is
  // somebody else's published claim, so the credit is not decoration on it — it is
  // the thing that makes it showable. These two tests are what stops a later
  // restyle from separating them.
  it("shows a Publisher's leaning in the rater's own words, with the rater named", async () => {
    renderArticle({ publisherLeaning: allSidesRating });

    const card = await screen.findByRole("region", { name: "Publisher" });
    expect(within(card).getByText("Lean Left")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "AllSides media bias ratings" })).toHaveAttribute(
      "href",
      allSidesRating.source.url,
    );
    expect(screen.getByText(/rates no publisher itself/)).toBeInTheDocument();
  });

  it("carries the rating's licence wherever the rating is", async () => {
    renderArticle({ publisherLeaning: allSidesRating });

    expect(await screen.findByText(/AllSides Media Bias Ratings/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "CC BY-NC 4.0" })).toHaveAttribute(
      "href",
      allSidesRating.source.licenceUrl,
    );
  });

  it("states an unrated Publisher as unrated, and claims no licence it is not using", async () => {
    renderArticle();

    // The honest empty state: no rating exists, so none is implied — and with no
    // rating on the page there is nothing to attribute either.
    expect(await screen.findByText("No published rating")).toBeInTheDocument();
    expect(screen.getByText(/reproduces ratings rather than making them/)).toBeInTheDocument();
    expect(screen.queryByText(/CC BY-NC/)).not.toBeInTheDocument();
  });

  it("goes back to its parent Story, not the Stories index", async () => {
    renderArticle();

    expect(await screen.findByRole("link", { name: `Back to ${story.title}` })).toHaveAttribute(
      "href",
      "/stories/s1",
    );
  });
});
