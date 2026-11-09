import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import ArticlesPage from "./page";
import { jsonResponse, listEnvelope, renderWithProviders } from "@/test/renderWithProviders";

// A router that behaves like the address bar: a push changes the query string and re-renders what reads it,
// as it did with react-router's setSearchParams.
const nav = vi.hoisted(() => ({ search: "", listeners: new Set<() => void>() }));
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const push = (url: string) => {
    nav.search = url.split("?")[1] ?? "";
    nav.listeners.forEach((listener) => listener());
  };
  return {
    useRouter: () => ({ push, replace: push }),
    usePathname: () => "/articles",
    useSearchParams: () => {
      const search = useSyncExternalStore(
        (listener) => {
          nav.listeners.add(listener);
          return () => nav.listeners.delete(listener);
        },
        () => nav.search,
      );
      return new URLSearchParams(search);
    },
  };
});

beforeEach(() => {
  vi.clearAllMocks();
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
});
