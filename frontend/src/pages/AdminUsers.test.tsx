import { describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AdminUsers from "./AdminUsers";
import { setToken } from "../auth/token";
import { jsonResponse, renderWithProviders } from "../test/renderWithProviders";

const target = {
  id: "u2",
  email: "target@tessera.local",
  role: "student",
  colorMode: "system",
  active: true,
  createdAt: "2026-09-01T10:00:00.000Z",
};

// The three commands on a user record all ask before they fire, and none of
// them is a bare click anymore: a mis-click on the role select or the
// deactivate button used to change somebody's account with no way back.
function renderDetail() {
  setToken("a.jwt.token");
  return renderWithProviders(<AdminUsers />, {
    route: "/admin/users/u2",
    path: "/admin/users/:id",
    probe: { path: "/admin/users", element: <p>Users index</p> },
  });
}

describe("AdminUserDetail — destructive commands confirm first", () => {
  it("asks before changing a role, and a cancelled ask changes nothing", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(target));

    renderDetail();
    const select = await screen.findByLabelText("Role");
    expect(select).toHaveValue("student");

    await userEvent.selectOptions(select, "investor");

    expect(await screen.findByRole("heading", { name: "Change role to Investor?" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("heading", { name: "Change role to Investor?" })).not.toBeInTheDocument();
    // One request in the log — the record load. The cancelled confirm fired none.
    expect(vi.mocked(fetch).mock.calls).toHaveLength(1);
    expect(screen.getByLabelText("Role")).toHaveValue("student");
  });

  it("fires the role change only from the confirmation", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse(target))
      .mockResolvedValueOnce(jsonResponse({ ...target, role: "investor" }));

    renderDetail();
    await userEvent.selectOptions(await screen.findByLabelText("Role"), "investor");
    await userEvent.click(await screen.findByRole("button", { name: "Make Investor" }));

    const [url, init] = vi.mocked(fetch).mock.calls[1] as [string, RequestInit];
    expect(url).toBe("/api/v1/admin/users/u2");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body as string)).toEqual({ role: "investor" });
    expect(await screen.findByLabelText("Role")).toHaveValue("investor");
  });

  it("asks before deactivating", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(target));

    renderDetail();
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate account" }));

    expect(await screen.findByRole("heading", { name: "Deactivate this account?" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(vi.mocked(fetch).mock.calls).toHaveLength(1);
  });

  it("deletes only after the account's email is typed exactly", async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse(target))
      .mockResolvedValueOnce(jsonResponse(undefined, 204))
      .mockResolvedValue(jsonResponse({ items: [], page: 1, pageSize: 20, total: 0, totalPages: 1 }));

    renderDetail();
    await userEvent.click(await screen.findByRole("button", { name: "Delete account" }));

    const destroy = await screen.findByRole("button", { name: "Delete this account" });
    expect(destroy).toBeDisabled();

    await userEvent.type(screen.getByLabelText("Type target@tessera.local to confirm"), "target@tessera");
    expect(destroy).toBeDisabled();

    await userEvent.type(screen.getByLabelText("Type target@tessera.local to confirm"), ".local");
    expect(destroy).toBeEnabled();
    await userEvent.click(destroy);

    const [url, init] = vi.mocked(fetch).mock.calls[1] as [string, RequestInit];
    expect(url).toBe("/api/v1/admin/users/u2");
    expect(init.method).toBe("DELETE");
    // Back to the register the deletion changed.
    expect(await screen.findByText("Users index")).toBeInTheDocument();
  });
});
