import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AdminUsersPage from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

const router = { push: vi.fn(), replace: vi.fn() };
let search = "";
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/admin/users",
  useSearchParams: () => new URLSearchParams(search),
}));

const user = (n: number, extra = {}) => ({
  id: `u${n}`, email: `user${n}@tessera.local`, role: "student", colorMode: "system", active: true, createdAt: "2026-09-01T10:00:00.000Z", ...extra,
});
const envelope = (items: unknown[], page = 1, total = items.length, totalPages = 1) => ({ items, page, pageSize: 20, total, totalPages });

beforeEach(() => {
  vi.clearAllMocks();
  search = "";
});

describe("Admin users index", () => {
  it("lists users as register entries that link to their record", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(envelope([user(1), user(2, { active: false, role: "admin" })])));
    renderWithProviders(<AdminUsersPage />);
    const link = await screen.findByRole("link", { name: "user2@tessera.local" });
    expect(link).toHaveAttribute("href", "/admin/users/u2");
    expect(within(link.closest("li")!).getByText("Deactivated")).toBeInTheDocument();
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe("/api/v1/admin/users?page=1");
  });

  it("sends the address bar's filters and page to the API", async () => {
    search = "q=ab&role=investor&active=false&page=2";
    vi.mocked(fetch).mockResolvedValue(jsonResponse(envelope([user(1)], 2, 21, 2)));
    renderWithProviders(<AdminUsersPage />);
    await screen.findByRole("link", { name: "user1@tessera.local" });
    const url = new URL(String(vi.mocked(fetch).mock.calls[0][0]), "http://x");
    expect(Object.fromEntries(url.searchParams)).toEqual({ page: "2", q: "ab", role: "investor", active: "false" });
  });

  it("puts a changed filter in the address and starts again from page 1", async () => {
    search = "page=3";
    vi.mocked(fetch).mockResolvedValue(jsonResponse(envelope([user(1)])));
    renderWithProviders(<AdminUsersPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Role"), "admin");
    expect(router.push).toHaveBeenCalledWith("/admin/users?role=admin");
  });

  it("pages through the address", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(envelope([user(1)], 1, 25, 2)));
    renderWithProviders(<AdminUsersPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Next" }));
    expect(router.push).toHaveBeenCalledWith("/admin/users?page=2");
  });

  it("says when nothing matches, differently from a failed request", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(envelope([], 1, 0)));
    renderWithProviders(<AdminUsersPage />);
    expect(await screen.findByText("No users match these filters.")).toBeInTheDocument();
  });

  it("states a refusal, and a failure with a retry", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ error: "You do not have access to this resource" }, 403));
    const { unmount } = renderWithProviders(<AdminUsersPage />);
    expect(await screen.findByRole("alert", { name: "Restricted to your role" })).toBeInTheDocument();
    unmount();
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ error: "boom" }, 500));
    renderWithProviders(<AdminUsersPage />);
    await waitFor(() => expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument());
  });
});
