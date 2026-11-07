import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Account from "./page";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

const router = { push: vi.fn(), replace: vi.fn() };
const signOut = vi.fn();
const newAddress = {
  id: "idn_new",
  prepareVerification: vi.fn(),
  attemptVerification: vi.fn(),
};
const oldAddress = { destroy: vi.fn() };
const clerkUser = {
  createEmailAddress: vi.fn(),
  update: vi.fn(),
  updatePassword: vi.fn(),
  primaryEmailAddress: oldAddress,
};

vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/account" }));
vi.mock("@clerk/nextjs", () => ({
  useClerk: () => ({ signOut }),
  useUser: () => ({ user: clerkUser, isLoaded: true }),
  useAuth: () => ({ isSignedIn: true, isLoaded: true }),
}));

const me = { id: "u1", email: "student@tessera.local", role: "student", colorMode: "system", active: true };
const calls = () => vi.mocked(fetch).mock.calls.map(([url, init]) => [String(url), (init as RequestInit | undefined)?.method ?? "GET", init?.body && JSON.parse(String((init as RequestInit).body))]);

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetch).mockResolvedValue(jsonResponse(me));
  newAddress.prepareVerification.mockResolvedValue(undefined);
  newAddress.attemptVerification.mockResolvedValue(undefined);
  clerkUser.createEmailAddress.mockResolvedValue(newAddress);
  clerkUser.update.mockResolvedValue(undefined);
  clerkUser.updatePassword.mockResolvedValue(undefined);
  oldAddress.destroy.mockResolvedValue(undefined);
});

describe("Account", () => {
  it("states the email, the role and the Role Theme the role decides", async () => {
    renderWithProviders(<Account />);

    expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();
    expect(screen.getByText("studio — set by your role")).toBeInTheDocument();
    expect(screen.getByText("student")).toBeInTheDocument();
  });

  it("saves the appearance and writes the answer straight into the identity cache", async () => {
    renderWithProviders(<Account />);
    const select = await screen.findByLabelText("Appearance");
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ ...me, colorMode: "dark" }));

    await userEvent.selectOptions(select, "dark");

    await waitFor(() => expect(calls()).toContainEqual(["/api/v1/auth/me", "PATCH", { colorMode: "dark" }]));
    await waitFor(() => expect(screen.getByLabelText("Appearance")).toHaveValue("dark"));
  });

  it("changes the email through Clerk's emailed code, then lets the local row follow", async () => {
    renderWithProviders(<Account />);
    const field = await screen.findByLabelText("Email", { selector: "input" });
    await userEvent.clear(field);
    await userEvent.type(field, "new@tessera.local");
    await userEvent.click(screen.getByRole("button", { name: "Save email" }));

    expect(await screen.findByLabelText("Verification code")).toBeInTheDocument();
    expect(clerkUser.createEmailAddress).toHaveBeenCalledWith({ email: "new@tessera.local" });
    expect(newAddress.prepareVerification).toHaveBeenCalledWith({ strategy: "email_code" });
    expect(calls().some(([, method]) => method === "PATCH")).toBe(false); // nothing local until verified

    vi.mocked(fetch).mockResolvedValue(jsonResponse({ ...me, email: "new@tessera.local" }));
    await userEvent.type(screen.getByLabelText("Verification code"), "424242");
    await userEvent.click(screen.getByRole("button", { name: "Verify and save email" }));

    await waitFor(() => expect(calls()).toContainEqual(["/api/v1/auth/me", "PATCH", { email: "new@tessera.local" }]));
    expect(newAddress.attemptVerification).toHaveBeenCalledWith({ code: "424242" });
    expect(clerkUser.update).toHaveBeenCalledWith({ primaryEmailAddressId: "idn_new" });
    await waitFor(() => expect(oldAddress.destroy).toHaveBeenCalled());
  });

  it("names a wrong email code in the field and changes nothing", async () => {
    newAddress.attemptVerification.mockRejectedValue({ errors: [{ code: "form_code_incorrect" }] });
    renderWithProviders(<Account />);
    const field = await screen.findByLabelText("Email", { selector: "input" });
    await userEvent.clear(field);
    await userEvent.type(field, "new@tessera.local");
    await userEvent.click(screen.getByRole("button", { name: "Save email" }));
    await userEvent.type(await screen.findByLabelText("Verification code"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verify and save email" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("That code is not right");
    expect(clerkUser.update).not.toHaveBeenCalled();
  });

  it("changes the password through Clerk, and says so when the current one is wrong", async () => {
    clerkUser.updatePassword.mockRejectedValueOnce({ errors: [{ code: "form_password_incorrect" }] });
    renderWithProviders(<Account />);
    await userEvent.type(await screen.findByLabelText("Current password"), "wrong-one");
    await userEvent.type(screen.getByLabelText("New password"), "brand-new-password");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Current password is incorrect");

    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    await waitFor(() => expect(screen.getByLabelText("New password")).toHaveValue(""));
    expect(clerkUser.updatePassword).toHaveBeenLastCalledWith({ currentPassword: "wrong-one", newPassword: "brand-new-password" });
  });

  it("deletes the account only after the email is typed, then signs out", async () => {
    renderWithProviders(<Account />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete account" }));
    const dialog = await screen.findByRole("alertdialog");
    const destroy = within(dialog).getByRole("button", { name: "Delete this account" });
    expect(destroy).toBeDisabled();
    expect(within(dialog).queryByLabelText("Your current password")).not.toBeInTheDocument();

    vi.mocked(fetch).mockResolvedValue({ ok: true, status: 204, clone: () => ({}) } as unknown as Response);
    await userEvent.type(within(dialog).getByLabelText("Type student@tessera.local to confirm"), "student@tessera.local");
    await userEvent.click(destroy);

    await waitFor(() => expect(calls()).toContainEqual(["/api/v1/auth/me", "DELETE", undefined]));
    await waitFor(() => expect(signOut).toHaveBeenCalled());
    expect(router.push).toHaveBeenCalledWith("/login");
  });
});
