import { beforeEach, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import AuthenticatedLayout from "./layout";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

const { auth, redirect } = vi.hoisted(() => ({
  auth: vi.fn(),
  redirect: vi.fn(() => { throw new Error("redirect:/login"); }),
}));

vi.mock("@clerk/nextjs/server", () => ({ auth }));
vi.mock("@clerk/nextjs", () => ({ useClerk: () => ({ signOut: vi.fn() }) }));
vi.mock("next/navigation", () => ({
  redirect,
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn() }),
}));

beforeEach(() => {
  vi.clearAllMocks();
});

it("redirects a signed-out visitor before rendering protected content", async () => {
  auth.mockResolvedValue({ isAuthenticated: false });

  await expect(AuthenticatedLayout({ children: <p>Protected content</p> })).rejects.toThrow("redirect:/login");
  expect(redirect).toHaveBeenCalledWith("/login");
  expect(fetch).not.toHaveBeenCalled();
});

it("renders children in the app shell for a signed-in visitor", async () => {
  auth.mockResolvedValue({ isAuthenticated: true });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  vi.mocked(fetch).mockResolvedValue(jsonResponse({
    id: "u1", email: "student@tessera.local", role: "student", colorMode: "system", active: true,
  }));

  renderWithProviders(await AuthenticatedLayout({ children: <p>Protected content</p> }));

  expect(screen.getByText("Protected content")).toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument();
  expect(await screen.findByText("student@tessera.local")).toBeInTheDocument();
  expect(redirect).not.toHaveBeenCalled();
});
