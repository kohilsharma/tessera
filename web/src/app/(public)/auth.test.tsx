import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Login from "./login/page";
import Register from "./register/page";
import { NO_LOCAL_ACCOUNT } from "@/api/client";
import { readRoleHint } from "@/lib/session";
import { useSignOut } from "@/lib/useSignOut";
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

// Clerk and the router are the only things replaced, besides the network: the pages run their own
// forms, validation, the real fetch layer and the real theme sweep.
const router = { push: vi.fn(), replace: vi.fn() };
const authState: { isLoaded: boolean; isSignedIn: boolean } = { isLoaded: true, isSignedIn: false };
const signIn = {
  status: "needs_first_factor",
  password: vi.fn(),
  finalize: vi.fn(),
  reset: vi.fn(),
  mfa: { sendEmailCode: vi.fn(), verifyEmailCode: vi.fn() },
};
const signUp = {
  status: "missing_requirements",
  password: vi.fn(),
  finalize: vi.fn(),
  reset: vi.fn(),
  verifications: { sendEmailCode: vi.fn(), verifyEmailCode: vi.fn() },
};
const signOut = vi.fn();

vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => authState,
  useSignIn: () => ({ signIn, fetchStatus: "idle" }),
  useSignUp: () => ({ signUp, fetchStatus: "idle" }),
  useClerk: () => ({ signOut }),
}));

const me = (role = "student", colorMode = "system") => ({ id: "u1", email: "student@tessera.local", role, colorMode, active: true });
const clerkError = (code: string, longMessage = "Clerk says no") => ({ code, message: longMessage, longMessage, errors: [{ code, longMessage }] });

beforeEach(() => {
  vi.clearAllMocks();
  authState.isSignedIn = false;
  signIn.status = "needs_first_factor";
  signUp.status = "missing_requirements";
  signIn.password.mockResolvedValue({ error: null });
  signIn.finalize.mockResolvedValue({ error: null });
  signIn.mfa.sendEmailCode.mockResolvedValue({ error: null });
  signUp.password.mockResolvedValue({ error: null });
  signUp.verifications.sendEmailCode.mockResolvedValue({ error: null });
  signUp.verifications.verifyEmailCode.mockResolvedValue({ error: null });
  signUp.finalize.mockResolvedValue({ error: null });
  document.documentElement.dataset.theme = "newsroom";
  document.documentElement.classList.remove("dark", "theme-transition");
});

describe("Register - inline validation", () => {
  it("rejects a malformed email before any request", async () => {
    renderWithProviders(<Register />);

    await userEvent.type(screen.getByLabelText("Email"), "not-an-email");
    await userEvent.type(screen.getByLabelText("Password"), "correct-horse");
    await userEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Enter a valid email address");
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
    expect(signUp.password).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("rejects a password under the minimum length before any request", async () => {
    renderWithProviders(<Register />);

    await userEvent.type(screen.getByLabelText("Email"), "new@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Password must be at least 8 characters");
    expect(signUp.password).not.toHaveBeenCalled();
  });

  it("surfaces the duplicate-email refusal in the reference's words", async () => {
    signUp.password.mockResolvedValue({ error: clerkError("form_identifier_exists") });

    renderWithProviders(<Register />);
    await userEvent.type(screen.getByLabelText("Email"), "taken@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "correct-horse");
    await userEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Email is already registered");
    expect(signUp.verifications.sendEmailCode).not.toHaveBeenCalled();
  });

  it("offers Student and Investor only", () => {
    renderWithProviders(<Register />);
    const options = [...screen.getByLabelText("Role").querySelectorAll("option")].map((o) => o.value);
    expect(options).toEqual(["student", "investor"]);
  });
});

describe("Register - verification and the local account", () => {
  async function fillAndSubmit(role = "investor") {
    await userEvent.type(screen.getByLabelText("Email"), "new@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "correct-horse");
    await userEvent.selectOptions(screen.getByLabelText("Role"), role);
    await userEvent.click(screen.getByRole("button", { name: "Register" }));
  }

  it("asks for the emailed code after Clerk accepts the details", async () => {
    renderWithProviders(<Register />);
    await fillAndSubmit();

    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    expect(signUp.password).toHaveBeenCalledWith({ emailAddress: "new@example.com", password: "correct-horse" });
    expect(signUp.verifications.sendEmailCode).toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled(); // no local account until the email is verified
  });

  it("states a failed resend instead of claiming a new code is on its way", async () => {
    renderWithProviders(<Register />);
    await fillAndSubmit();
    signUp.verifications.sendEmailCode.mockResolvedValueOnce({ error: clerkError("too_many_requests", "Try again later") });
    await userEvent.click(await screen.findByRole("button", { name: "Send a new code" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again later");
    expect(screen.queryByText(/A new code is on its way/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send a new code" }));
    expect(await screen.findByText(/A new code is on its way/)).toBeInTheDocument();
  });

  it("refuses a wrong code in the field's own treatment", async () => {
    signUp.verifications.verifyEmailCode.mockResolvedValue({ error: clerkError("form_code_incorrect") });
    renderWithProviders(<Register />);
    await fillAndSubmit();

    await userEvent.type(await screen.findByLabelText("Verification code"), "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("That code is not right");
    expect(signUp.finalize).not.toHaveBeenCalled();
  });

  it("creates the local account with the chosen role once the code is right, then enters the app", async () => {
    signUp.verifications.verifyEmailCode.mockImplementation(async () => {
      signUp.status = "complete";
      return { error: null };
    });
    vi.mocked(fetch).mockImplementation((input) =>
      Promise.resolve(String(input).endsWith("/auth/register") ? jsonResponse({ user: me("investor") }, 201) : jsonResponse(me("investor"))),
    );

    renderWithProviders(<Register />);
    await fillAndSubmit("investor");
    await userEvent.type(await screen.findByLabelText("Verification code"), "424242");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/dashboard"));
    const [url, init] = vi.mocked(fetch).mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/auth/register");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ role: "investor" }); // the email comes from Clerk, not the body
    expect(readRoleHint()).toBe("investor");
  });

  it("sends a signed-in Clerk user with no local account to finish, asking only for the role", async () => {
    authState.isSignedIn = true;
    let registered = false;
    vi.mocked(fetch).mockImplementation((input) => {
      if (String(input).endsWith("/auth/register")) {
        registered = true;
        return Promise.resolve(jsonResponse({ user: me() }, 201));
      }
      return Promise.resolve(registered ? jsonResponse(me()) : jsonResponse({ error: NO_LOCAL_ACCOUNT }, 401));
    });

    renderWithProviders(<Register />);

    expect(await screen.findByRole("heading", { name: "Finish registration" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "terms of use" })).toHaveAttribute("href", "/terms");
    await userEvent.click(screen.getByRole("button", { name: "Finish registration" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/dashboard"));
  });

  it("sends a signed-in user who already has an account to the dashboard", async () => {
    authState.isSignedIn = true;
    vi.mocked(fetch).mockResolvedValue(jsonResponse(me()));

    renderWithProviders(<Register />);

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
  });

  it("treats 'an account already exists' on the finish step as done", async () => {
    authState.isSignedIn = true;
    let registerTried = false;
    vi.mocked(fetch).mockImplementation((input) => {
      if (String(input).endsWith("/auth/register")) {
        registerTried = true;
        return Promise.resolve(jsonResponse({ error: "An account already exists for this sign-in" }, 409));
      }
      return Promise.resolve(registerTried ? jsonResponse(me()) : jsonResponse({ error: NO_LOCAL_ACCOUNT }, 401));
    });

    renderWithProviders(<Register />);
    await userEvent.click(await screen.findByRole("button", { name: "Finish registration" }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/dashboard"));
  });

  it("disables the submit button while Clerk is working", async () => {
    let resolve: (value: { error: null }) => void = () => {};
    signUp.password.mockReturnValue(new Promise((r) => (resolve = r)));

    renderWithProviders(<Register />);
    await userEvent.type(screen.getByLabelText("Email"), "new@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "correct-horse");
    await userEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(await screen.findByRole("button", { name: "Registering…" })).toBeDisabled();
    resolve({ error: null });
    await screen.findByRole("heading", { name: "Check your email" });
  });
});

describe("Login", () => {
  it("states initial code delivery failure without opening verification", async () => {
    signIn.password.mockImplementation(async () => { signIn.status = "needs_client_trust"; return { error: null }; });
    signIn.mfa.sendEmailCode.mockResolvedValueOnce({ error: clerkError("too_many_requests", "Try again later") });
    renderWithProviders(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "student@tessera.local");
    await userEvent.type(screen.getByLabelText("Password"), "current-password");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again later");
    expect(screen.queryByLabelText("Verification code")).not.toBeInTheDocument();
  });

  it("states a failed login-code resend and leaves retry available", async () => {
    signIn.password.mockImplementation(async () => { signIn.status = "needs_client_trust"; return { error: null }; });
    renderWithProviders(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "student@tessera.local");
    await userEvent.type(screen.getByLabelText("Password"), "current-password");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));
    signIn.mfa.sendEmailCode.mockResolvedValueOnce({ error: clerkError("too_many_requests", "Try again later") });
    await userEvent.click(await screen.findByRole("button", { name: "Send a new code" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again later");
    expect(screen.queryByText(/A new code is on its way/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send a new code" })).toBeEnabled();
  });
  it("names the blank fields without telling a visitor which half was wrong", async () => {
    renderWithProviders(<Login />);

    await userEvent.click(screen.getByRole("button", { name: "Log in" }));

    const alerts = await screen.findAllByRole("alert");
    expect(alerts.map((a) => a.textContent)).toEqual(["Enter your email address", "Enter your password"]);
    expect(signIn.password).not.toHaveBeenCalled();
  });

  it.each(["form_password_incorrect", "form_identifier_not_found"])("answers %s with the one message the reference gave for both halves", async (code) => {
    signIn.password.mockResolvedValue({ error: clerkError(code) });

    renderWithProviders(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "student@tessera.local");
    await userEvent.type(screen.getByLabelText("Password"), "wrong-password");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
    expect(router.push).not.toHaveBeenCalled();
  });

  // #75's "switching accounts visibly switches products", at the seam where a session begins: the
  // login page is painted signed-out Newsroom, and the answer that carries the role repaints it.
  it("repaints the page as the signed-in role's product, then leaves after the sweep", async () => {
    signIn.password.mockImplementation(async () => {
      signIn.status = "complete";
      return { error: null };
    });
    vi.mocked(fetch).mockResolvedValue(jsonResponse(me("investor", "dark")));

    renderWithProviders(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "investor@tessera.local");
    await userEvent.type(screen.getByLabelText("Password"), "tessera-demo");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));

    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("terminal"));
    expect(document.documentElement).toHaveClass("dark");
    expect(document.documentElement).toHaveClass("theme-transition");
    // #78: still the page being retinted, the button idle-labelled and disabled, not narrating.
    expect(screen.getByRole("button", { name: "Log in" })).toBeDisabled();
    expect(router.push).not.toHaveBeenCalled();

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/dashboard"), { timeout: 3000 });
    expect(readRoleHint()).toBe("investor");
  });

  it("asks for an emailed code on a device Clerk has not seen, then signs in", async () => {
    signIn.password.mockImplementation(async () => {
      signIn.status = "needs_client_trust";
      return { error: null };
    });
    signIn.mfa.sendEmailCode.mockResolvedValue({ error: null });
    signIn.mfa.verifyEmailCode.mockImplementation(async () => {
      signIn.status = "complete";
      return { error: null };
    });
    vi.mocked(fetch).mockResolvedValue(jsonResponse(me()));

    renderWithProviders(<Login />);
    await userEvent.type(screen.getByLabelText("Email"), "student@tessera.local");
    await userEvent.type(screen.getByLabelText("Password"), "tessera-demo");
    await userEvent.click(screen.getByRole("button", { name: "Log in" }));

    await userEvent.type(await screen.findByLabelText("Verification code"), "424242");
    await userEvent.click(screen.getByRole("button", { name: "Verify" }));

    expect(signIn.mfa.verifyEmailCode).toHaveBeenCalledWith({ code: "424242" });
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/dashboard"), { timeout: 3000 });
  });
});

describe("sign-out", () => {
  function SignOutButton() {
    const out = useSignOut();
    return <button onClick={() => void out()}>out</button>;
  }

  it("puts the signed-out product back and leaves for /login", async () => {
    document.documentElement.dataset.theme = "terminal";
    document.documentElement.classList.add("dark");
    localStorage.setItem("tessera_role", "investor");

    renderWithProviders(<SignOutButton />);
    await userEvent.click(screen.getByRole("button", { name: "out" }));

    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/login"));
    expect(document.documentElement.dataset.theme).toBe("newsroom");
    expect(document.documentElement).not.toHaveClass("dark");
    expect(readRoleHint()).toBeNull();
    expect(signOut).toHaveBeenCalled();
  });
});
