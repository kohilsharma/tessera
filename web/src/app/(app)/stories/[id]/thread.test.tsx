import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoryDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import type { StoryThread, UserRole } from "@/api/client";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "s3" }),
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  usePathname: () => "/stories/s3",
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => vi.clearAllMocks());

// S05-02 (#275): the Thread a Story is in, on its record.

const step = (n: number, shortHeadline: string | null = `Short ${n}`) => ({
  id: `s${n}`, title: `Full title ${n}`, shortHeadline, firstSeenAt: `2026-12-0${n}T09:00:00.000Z`, publisherCount: n,
});
const seven = [1, 2, 3, 4, 5, 6, 7].map((n) => step(n));
const pick = (...ns: number[]) => ns.map((n) => seven[n - 1]);

function render(thread: StoryThread | null, role: UserRole = "student", remove?: () => Response) {
  let current = thread;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "DELETE" && remove) {
      const answer = remove();
      if (answer.ok) current = null;
      return answer;
    }
    if (path.includes("/auth/me")) return jsonResponse({ id: role, email: `${role}@example.com`, role, colorMode: "light" });
    if (path.includes("/timeline")) return jsonResponse({ from: null, to: null, granularity: "day", points: [], events: [], volume: [] });
    if (path.includes("/analysis")) return jsonResponse(null);
    return jsonResponse({
      id: "s3", slug: "three", title: "Full title 3", summary: null, category: "world", firstSeenAt: "2026-12-03T09:00:00.000Z",
      lastSeenAt: "2026-12-03T09:00:00.000Z", lastUpdatedAt: "2026-12-03T09:00:00.000Z", articleCount: 0,
      coverageSpectrum: { left: 0, centre: 0, right: 0, unrated: 0, total: 0, blindspot: null }, articles: [], thread: current,
    });
  });
  return renderWithProviders(<StoryDetailPage />);
}

const titles = (region: HTMLElement) => within(region).getAllByRole("link").map((link) => link.textContent);

describe("Story detail: its Thread", () => {
  it("lists the steps before this Story and those after it apart, with date and Publishers", async () => {
    render({ total: 7, stories: seven, steps: pick(1, 3, 4, 6, 7) });
    const earlier = await screen.findByRole("region", { name: "Earlier in this affair" });
    expect(titles(earlier)).toEqual(["Short 1"]);
    expect(within(earlier).getByRole("link", { name: "Short 1" })).toHaveAttribute("href", "/stories/s1");
    expect(earlier).toHaveTextContent("Showing 1 of 2");
    expect(within(earlier).getByText(new Date(seven[0].firstSeenAt).toLocaleDateString())).toBeInTheDocument();
    expect(earlier).toHaveTextContent("1 publisher");
    expect(titles(screen.getByRole("region", { name: "Later in this affair" }))).toEqual(["Short 4", "Short 6", "Short 7"]);
  });

  it("shows the rest when asked", async () => {
    render({ total: 7, stories: seven, steps: pick(1, 3, 4, 6, 7) });
    await userEvent.click(await screen.findByRole("button", { name: "Show all 7 Stories" }));
    expect(titles(screen.getByRole("region", { name: "Earlier in this affair" }))).toEqual(["Short 1", "Short 2"]);
    expect(titles(screen.getByRole("region", { name: "Later in this affair" }))).toEqual(["Short 4", "Short 5", "Short 6", "Short 7"]);
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("shows the title of a Story without a short headline, and no button when nothing is left out", async () => {
    const stories = [step(1, null), step(3)];
    render({ total: 2, stories, steps: stories });
    expect(titles(await screen.findByRole("region", { name: "Earlier in this affair" }))).toEqual(["Full title 1"]);
    expect(screen.queryByRole("region", { name: "Later in this affair" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("lists the other Story of the same day when this one is the only step", async () => {
    const same = { ...step(2), firstSeenAt: "2026-12-03T01:00:00.000Z" };
    render({ total: 2, stories: [same, step(3)], steps: [step(3)] });
    expect(titles(await screen.findByRole("region", { name: "Earlier in this affair" }))).toEqual(["Short 2"]);
  });

  it("says nothing about a Thread when there is none", async () => {
    render(null, "admin");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByText(/in this affair/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove from this Thread" })).toBeNull();
  });

  it("offers the removal to an Admin alone, after a confirmation", async () => {
    const remove = vi.fn(() => new Response(null, { status: 204 }));
    render({ total: 7, stories: seven, steps: pick(1, 3, 4, 6, 7) }, "admin", remove);
    await userEvent.click(await screen.findByRole("button", { name: "Remove from this Thread" }));
    expect(remove).not.toHaveBeenCalled();
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove for good" }));
    await waitFor(() => expect(screen.queryByText(/in this affair/)).toBeNull());
    const sent = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "DELETE");
    expect(sent?.[0]).toBe("/api/v1/stories/s3/thread");
  });

  it("does not offer the removal to a reader", async () => {
    render({ total: 7, stories: seven, steps: pick(1, 3, 4, 6, 7) }, "investor");
    await screen.findByRole("region", { name: "Earlier in this affair" });
    expect(screen.queryByRole("button", { name: "Remove from this Thread" })).toBeNull();
  });

  it("says so in the dialog when the removal failed", async () => {
    render({ total: 7, stories: seven, steps: pick(1, 3, 4, 6, 7) }, "admin", () => jsonResponse({ error: "This Story is not in a Thread" }, 404));
    await userEvent.click(await screen.findByRole("button", { name: "Remove from this Thread" }));
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove for good" }));
    expect(await within(screen.getByRole("alertdialog")).findByRole("alert")).toHaveTextContent("This Story is not in a Thread");
  });
});
