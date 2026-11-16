import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { nav } from "@/test/navigation";
import ArticlesPage from "./page";
import { jsonResponse, listEnvelope, renderWithProviders } from "@/test/renderWithProviders";

beforeEach(() => {
  vi.clearAllMocks();
  nav.pathname = "/articles";
  nav.search = "";
});


const article = {
  id: "a1",
  title: "Pilot line targets 2027 output",
  url: "https://meridian.example/report",
  publishedAt: "2026-01-04T00:00:00Z",
  analysisTextMode: "manual_fixture" as const,
  publisher: { id: "p1", name: "Meridian Wire", domain: "meridian.example" },
  publisherLeaning: null,
  story: { id: "s1", slug: "pilot-line", title: "Semiconductor alliance moves to fabrication" },
};

// Chapter 04 item 6: the index is presentation over a list the backend already
// keeps inside the accepted-membership invariant, so what this file holds is the
// row's content contract — the facts a corpus is scanned by — and the link into
// the record.
describe("Articles index", () => {
  it("lists each Article with its publisher, story, date and text mode, linking to the record", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([article], { total: 1, totalPages: 1 })));

    renderWithProviders(<ArticlesPage />);

    const entry = await screen.findByRole("listitem");
    expect(within(entry).getByRole("link", { name: article.title })).toHaveAttribute("href", "/articles/a1");
    expect(within(entry).getByText("Meridian Wire")).toBeInTheDocument();
    expect(within(entry).getByText(article.story.title)).toBeInTheDocument();
    expect(within(entry).getByText(new Date(article.publishedAt).toLocaleDateString())).toBeInTheDocument();
    expect(within(entry).getByText("Manual fixture")).toBeInTheDocument();
    // An unrated publisher is said in words, not left as a blank cell.
    expect(within(entry).getByText("No published rating")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "CC BY-NC 4.0" })).not.toBeInTheDocument();
  });

  it("asks with the API's own vocabulary when the filters narrow", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([article])));

    nav.search = "leaning=left&textMode=feed_excerpt&dateFrom=2026-01-01";
    renderWithProviders(<ArticlesPage />);

    await screen.findByRole("listitem");
    const asked = vi.mocked(fetch).mock.calls.map(([input]) => String(input)).find((url) => url.includes("/api/v1/articles"));
    expect(asked).toContain("leaning=left");
    expect(asked).toContain("textMode=feed_excerpt");
    expect(asked).toContain("dateFrom=2026-01-01");
  });

  it("opens the full rating credit by keyboard without a page-level paragraph", async () => {
    const publisherLeaning = {
      rating: "left", label: "Left", band: "left",
      source: {
        name: "AllSides", attribution: "AllSides Media Bias Ratings. AllSides Technologies, Inc.",
        url: "https://www.allsides.com/media-bias/media-bias-ratings",
        licence: "CC BY-NC 4.0", licenceUrl: "https://creativecommons.org/licenses/by-nc/4.0/",
      },
    };
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([
      { ...article, publisherLeaning }, { ...article, id: "a2", publisherLeaning },
    ])));
    renderWithProviders(<ArticlesPage />);
    const triggers = await screen.findAllByRole("button", { name: "AllSides media bias ratings" });
    expect(triggers).toHaveLength(2);
    expect(screen.queryByRole("link", { name: publisherLeaning.source.licence })).not.toBeInTheDocument();
    triggers[0].focus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByRole("link", { name: publisherLeaning.source.licence })).toHaveAttribute("href", publisherLeaning.source.licenceUrl);
    expect(screen.getAllByRole("link", { name: publisherLeaning.source.attribution })).toHaveLength(1);
  });
});
