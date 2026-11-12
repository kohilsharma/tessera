import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import StoryDetailPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";
import type { UserRole } from "@/api/client";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "s1" }),
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  usePathname: () => "/stories/s1",
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => vi.clearAllMocks());

// Ported from the Admin panel cases of frontend/src/pages/records.test.tsx (S01-21, #140): the Operator panel on a Story record,
// its provenance, the merge picker and the unmerge control. Only an Admin is shown it, and the API sends it to no one else.

const story = {
  id: "s1", slug: "semiconductor-alliance", title: "Semiconductor alliance moves to fabrication", summary: null, category: "technology" as const,
  firstSeenAt: "2026-01-02T00:00:00Z", lastSeenAt: "2026-01-09T00:00:00Z", lastUpdatedAt: "2026-01-08T00:00:00Z", articleCount: 0,
  coverageSpectrum: { left: 0, centre: 0, right: 0, unrated: 0, total: 0, blindspot: null }, articles: [],
};
const adminPanel = {
  clusteringRun: { id: "k1", status: "succeeded", startedAt: "2026-01-02T00:00:00Z", completedAt: null, embedded: 1, considered: 1, assigned: 0, heldForReview: 0, seeded: 2, unclustered: 0, storiesCreated: 1, errorSummary: null },
  latestAnalysis: { id: "g1", lens: "student_context", promptVersion: "2026-09-01", status: "completed", completedAt: "2026-01-03T00:00:00Z" },
  mergeHistory: [{ id: "m1", mergedStoryId: "s9", mergedStory: { title: "Absorbed Story" }, createdAt: "2026-01-05T00:00:00Z", articles: [] }],
  mergeHistoryTotal: 3,
};
const older = { ...story, id: "s-old", title: "Alliance, three weeks ago" };

function render(role: UserRole, body: Record<string, unknown> = {}, post?: (path: string) => Promise<Response>) {
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST" && post) return post(path);
    if (path.includes("/auth/me")) return jsonResponse({ id: role, email: `${role}@example.com`, role, colorMode: "light" });
    if (path.includes("/timeline")) return jsonResponse({ from: null, to: null, granularity: "day", points: [], events: [], volume: [] });
    if (path.includes("/analysis")) return jsonResponse(null);
    if (path.includes("/stories?")) return jsonResponse({ items: [older], page: 1, pageSize: 20, total: 1, totalPages: 1 });
    return jsonResponse({ ...story, ...body });
  });
  return renderWithProviders(<StoryDetailPage />);
}

describe("Story detail: the Admin Operator panel", () => {
  it("shows the pipeline provenance and the merge history to an Admin", async () => {
    render("admin", { adminPanel });
    const panel = await screen.findByRole("region", { name: "Admin panel" });
    expect(panel).toHaveTextContent(/succeeded · /);
    expect(panel).toHaveTextContent("2026-09-01 · student_context");
    expect(panel).toHaveTextContent("Showing 1 of 3 previous merges.");
    expect(within(panel).getByText("Absorbed Story")).toBeInTheDocument();
  });

  it("says so when no run assembled the Story and no analysis exists", async () => {
    render("admin", { adminPanel: { ...adminPanel, clusteringRun: null, latestAnalysis: null, mergeHistory: [], mergeHistoryTotal: 0 } });
    const panel = await screen.findByRole("region", { name: "Admin panel" });
    expect(panel).toHaveTextContent("Not assembled by a recorded run");
    expect(panel).toHaveTextContent("No analysis run yet");
    expect(within(panel).queryByRole("button", { name: "Unmerge" })).toBeNull();
  });

  it("is not rendered for a Student, whose payload carries no panel", async () => {
    render("student");
    await screen.findByRole("heading", { name: story.title });
    expect(screen.queryByRole("region", { name: "Admin panel" })).toBeNull();
  });

  it("merges the Story chosen in the picker into this one", async () => {
    render("admin", { adminPanel }, async () => jsonResponse({ survivorStoryId: "s1", mergedStoryId: "s-old", movedArticles: 2 }));
    const panel = await screen.findByRole("region", { name: "Admin panel" });
    const command = within(panel).getByRole("button", { name: "Merge" });
    expect(command).toBeDisabled();
    await userEvent.type(within(panel).getByLabelText(/Merge another Story/), "three");
    await userEvent.click(await screen.findByRole("option", { name: /three weeks ago/ }));
    await userEvent.click(command);
    await waitFor(() => {
      const posted = vi.mocked(fetch).mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === "POST");
      expect(posted?.[0]).toBe("/api/v1/clustering/merges");
      expect(posted?.[1]).toMatchObject({ body: JSON.stringify({ survivorStoryId: "s1", mergedStoryId: "s-old" }) });
    });
  });

  it("unmerges a previous merge and refetches the record", async () => {
    render("admin", { adminPanel }, async () => jsonResponse({ status: "unmerged", survivorStoryId: "s1", restoredStoryId: "s9", restoredArticles: 2 }));
    const panel = await screen.findByRole("region", { name: "Admin panel" });
    await userEvent.click(within(panel).getByRole("button", { name: "Unmerge" }));
    await waitFor(() => {
      const posted = vi.mocked(fetch).mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === "POST");
      expect(posted?.[0]).toBe("/api/v1/clustering/merges/m1/unmerge");
    });
  });

  it("states a refused unmerge beside the control", async () => {
    render("admin", { adminPanel }, async () => jsonResponse({ error: "This Story merge can no longer be reversed" }, 422));
    const panel = await screen.findByRole("region", { name: "Admin panel" });
    await userEvent.click(within(panel).getByRole("button", { name: "Unmerge" }));
    expect(await within(panel).findByRole("alert")).toHaveTextContent("Could not unmerge this Story: This Story merge can no longer be reversed");
  });
});
