import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoriesPage from "./page";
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
    usePathname: () => "/stories",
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


const story = {
  id: "s1",
  slug: "grid-interconnection-queue",
  title: "Grid interconnection queue reform",
  summary: null,
  category: "technology" as const,
  firstSeenAt: "2026-01-02T00:00:00Z",
  lastSeenAt: "2026-01-09T00:00:00Z",
  lastUpdatedAt: "2026-01-08T00:00:00Z",
  articleCount: 4,
  coverageSpectrum: { left: 1, centre: 2, right: 1, unrated: 0, total: 4, blindspot: null },
};

// The Index archetype is presentation, and jsdom cannot judge presentation. What
// it can hold is what this ticket actually changed in behaviour: the entry's
// content contract (an entry that stops carrying its category, coverage count,
// or first-seen date has stopped being scannable), the position statement, and
// the two empty states, which used to bleed into each other. The pending and
// error treatments are #30's shared components, already covered by the Briefs
// and Search tests — not re-covered here.
describe("Stories index — the entry register", () => {
  it("selects a Publisher suggestion and resets the index to page one", async () => {
    vi.mocked(fetch).mockImplementation(async (input) => String(input).includes("/publishers?")
      ? jsonResponse({ items: [{ id: "p1", name: "Meridian Wire", acceptedArticleCount: 4 }] })
      : jsonResponse(listEnvelope([story])));
    nav.search = "page=3";
    renderWithProviders(<StoriesPage />);
    await screen.findByRole("link", { name: story.title });
    await userEvent.type(screen.getByRole("combobox", { name: "Publisher" }), "Meridian");
    await userEvent.click(await screen.findByRole("option", { name: "Meridian Wire · 4 articles" }));
    await waitFor(() => {
      const request = vi.mocked(fetch).mock.calls.map(([input]) => String(input)).find((url) => url.includes("publisher=p1"));
      expect(request).toBeDefined();
      expect(new URL(request!, "https://stories.test").searchParams.get("page")).toBe("1");
    });
    expect(screen.getByRole("button", { name: /Meridian Wire - clear/ })).toBeInTheDocument();
  });

  it("shows each Story's category, coverage count, and first-seen date", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([story], { total: 4, totalPages: 1 })));

    renderWithProviders(<StoriesPage />);

    const entry = await screen.findByRole("listitem");
    expect(within(entry).getByRole("link", { name: story.title })).toHaveAttribute("href", "/stories/s1");
    expect(within(entry).getByText("technology")).toBeInTheDocument();
    expect(within(entry).getByText("4 articles")).toBeInTheDocument();
    expect(within(entry).getByText(new Date(story.firstSeenAt).toLocaleDateString())).toBeInTheDocument();
    // The update clock is a second date with its own label, not a restyled
    // first-seen: two clocks that mean different things.
    expect(within(entry).getByText("Updated")).toBeInTheDocument();
    expect(within(entry).getByText(new Date(story.lastUpdatedAt).toLocaleDateString())).toBeInTheDocument();
  });

  it("states the reader's position in the result set", async () => {
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse(listEnvelope([story], { page: 2, total: 24, totalPages: 3 })),
    );

    nav.search = "page=2";
    renderWithProviders(<StoriesPage />);

    expect(await screen.findByText("Entries 11–20 of 24 · Page 2 of 3")).toBeInTheDocument();
  });

  it("states the AllSides attribution once for a multi-row page, not once per row", async () => {
    const rows = ["s1", "s2", "s3"].map((id, index) => ({ ...story, id, title: `Story ${id}`, articleCount: index + 1 }));
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope(rows, { total: 3, totalPages: 1 })));

    renderWithProviders(<StoriesPage />);

    await screen.findAllByRole("listitem");
    // Every row paints a spectrum from the same ratings, so the credit those
    // ratings carry is said one time for the page (chapter 04 item 7).
    expect(screen.getAllByText(/AllSides Media Bias Ratings/)).toHaveLength(1);
  });

  it("filters by leaning and has-analysis through the API's own vocabulary", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([story])));

    renderWithProviders(<StoriesPage />);
    const user = userEvent.setup();
    await screen.findByRole("listitem");

    await user.selectOptions(screen.getByLabelText(/Leaning/), "right");
    await user.click(screen.getByLabelText(/Has analysis/));

    await waitFor(() => {
      const filtered = vi
        .mocked(fetch)
        .mock.calls.map(([input]) => String(input))
        .filter((url) => url.includes("leaning=right"))
        .at(-1);
      expect(filtered).toBeDefined();
      expect(filtered).toContain("hasAnalysis=true");
    });
  });
});

describe("Stories index — the two empty states", () => {
  it("tells an unfiltered reader the corpus needs seeding, with nothing to clear", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([])));

    renderWithProviders(<StoriesPage />);

    expect(await screen.findByText(/The corpus is empty/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear filters" })).not.toBeInTheDocument();
  });

  it("offers Clear filters, not the seeding note, when a filter emptied the list", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(listEnvelope([])));

    nav.search = "category=health";
    renderWithProviders(<StoriesPage />);

    expect(await screen.findByText("No Stories match these filters.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));

    await waitFor(() => expect(screen.getByText(/The corpus is empty/)).toBeInTheDocument());
  });
});
