import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { applyTheme, cancelThemeTransition, isDark, readModeHint, THEME_SWEEP_MS, themeForRole, themeTransitionSettled, transitionTheme, writeModeHint } from "@/lib/theme";
import { clearRoleHint, readRoleHint, writeRoleHint } from "@/lib/session";
import { ThemeSync } from "@/components/ThemeSync";

// Clerk's session state, which the tests set per case.
const clerkState: { isSignedIn: boolean | undefined } = { isSignedIn: true };
vi.mock("@clerk/nextjs", () => ({ useAuth: () => clerkState }));
import { jsonResponse, renderWithProviders } from "@/test/renderWithProviders";

// #75's contract, and the reason it is worth a test of its own: every visual rule
// in the app hangs off `data-theme` on <html>, so the mapping from a role to a
// theme name is the one place a wrong answer changes the whole product at once.
// jsdom applies no stylesheet, so what is testable here is the attribute and the
// class — which is exactly what CSS keys off.

const html = () => document.documentElement;

// jsdom implements no matchMedia at all, so the 'system' arm has nothing to read
// unless the test provides it. Stubbed rather than faked wholesale: only the one
// query the app asks about.
function stubPrefersDark(matches: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: query.includes("prefers-color-scheme: dark") && matches,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
}

beforeEach(() => {
  html().removeAttribute("data-theme");
  html().removeAttribute("data-color-mode");
  html().classList.remove("dark");
  // Leaves no sweep — and no unsettled promise — running into the next test.
  cancelThemeTransition();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the role sets the theme", () => {
  it.each([
    ["admin", "newsroom"],
    ["investor", "terminal"],
    ["student", "studio"],
  ])("themes %s as %s", (role, theme) => {
    expect(themeForRole(role)).toBe(theme);
  });

  it("themes a signed-out visitor as newsroom", () => {
    expect(themeForRole(null)).toBe("newsroom");
    expect(themeForRole(undefined)).toBe("newsroom");
  });

  // The fallback is not politeness: ~25 `font:` shorthands resolve --font-mono out
  // of a [data-theme] block, so an unset attribute is a broken page, not a plain
  // one. A role this build has never heard of still has to paint something.
  it.each(["constructor", "toString", "__proto__", "hasOwnProperty"])("themes the Object.prototype name %s as newsroom", (role) => {
    expect(themeForRole(role)).toBe("newsroom");
  });

  it("themes an unrecognised role as newsroom rather than leaving <html> unthemed", () => {
    applyTheme("auditor", "light");
    expect(html().dataset.theme).toBe("newsroom");
  });
});

describe("light/dark is the reader's half", () => {
  it("follows prefers-color-scheme when the mode is 'system'", () => {
    stubPrefersDark(true);
    expect(isDark("system")).toBe(true);

    stubPrefersDark(false);
    expect(isDark("system")).toBe(false);
  });

  it("overrides prefers-color-scheme when the mode names one", () => {
    stubPrefersDark(true);
    expect(isDark("light")).toBe(false);

    stubPrefersDark(false);
    expect(isDark("dark")).toBe(true);
  });

  it("reads light when nothing can answer the media query", () => {
    // No matchMedia at all — jsdom, and any environment that predates it.
    expect(isDark("system")).toBe(false);
  });

  it("carries the mode as a class on the same element as the theme", () => {
    applyTheme("investor", "dark");
    expect(html().dataset.theme).toBe("terminal");
    expect(html()).toHaveClass("dark");

    applyTheme("investor", "light");
    expect(html().dataset.theme).toBe("terminal");
    expect(html()).not.toHaveClass("dark");
  });
});

describe("the sign-in transition", () => {
  it("retints once and removes its transition state after 700ms", () => {
    vi.useFakeTimers();
    applyTheme(null, "light");

    transitionTheme("investor", "dark");

    expect(html()).toHaveClass("theme-transition");
    expect(html().dataset.theme).toBe("terminal");
    expect(html()).toHaveClass("dark");

    vi.advanceTimersByTime(699);
    expect(html()).toHaveClass("theme-transition");
    vi.advanceTimersByTime(1);
    expect(html()).not.toHaveClass("theme-transition");
    vi.useRealTimers();
  });

  it("swaps immediately when reduced motion is preferred", () => {
    vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
      matches: query.includes("prefers-reduced-motion: reduce"),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));

    transitionTheme("student", "light");

    expect(html().dataset.theme).toBe("studio");
    expect(html()).not.toHaveClass("theme-transition");
  });

  it("can cancel the sweep before signing out", () => {
    vi.useFakeTimers();
    transitionTheme("investor", "dark");
    cancelThemeTransition();
    expect(html()).not.toHaveClass("theme-transition");
    vi.advanceTimersByTime(700);
    expect(html()).not.toHaveClass("theme-transition");
  });

  // The reason the sweep is awaitable at all (#78): /login and /dashboard are
  // different layouts, so navigating replaces every node, and a CSS transition
  // cannot run on one the browser has only just inserted. Login holds the page
  // it is retinting until this settles.
  it("does not settle until the sweep is over", async () => {
    vi.useFakeTimers();
    transitionTheme("investor", "dark");

    let arrived = false;
    void themeTransitionSettled().then(() => (arrived = true));

    await vi.advanceTimersByTimeAsync(THEME_SWEEP_MS - 1);
    expect(arrived).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(arrived).toBe(true);
  });

  it("settles at once under reduced motion, so the swap costs nothing", async () => {
    vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
      matches: query.includes("prefers-reduced-motion: reduce"),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));

    transitionTheme("student", "light");

    await expect(themeTransitionSettled()).resolves.toBeUndefined();
  });

  // The cross-fade is safe only while ink and paper stay on the same sides of the
  // page. Crossing light/dark swaps them, so easing both walks the text through its
  // own background — 1.15:1 for ~122ms, measured in Chrome. styles.css keys the
  // exception off this class, so the class is the contract worth asserting.
  it("marks a sweep that also crosses light/dark, so ink and paper swap outright", () => {
    vi.useFakeTimers();
    applyTheme("admin", "light");

    transitionTheme("investor", "dark");

    expect(html()).toHaveClass("theme-transition");
    expect(html()).toHaveClass("theme-transition--mode-flip");
  });

  it("leaves a same-mode sweep to cross-fade, which is the common login", () => {
    vi.useFakeTimers();
    applyTheme("admin", "light");

    transitionTheme("investor", "light");

    expect(html()).toHaveClass("theme-transition");
    expect(html()).not.toHaveClass("theme-transition--mode-flip");
  });

  it("takes the mode-flip class off with the sweep", () => {
    vi.useFakeTimers();
    applyTheme("admin", "light");
    transitionTheme("investor", "dark");

    vi.advanceTimersByTime(THEME_SWEEP_MS);

    expect(html()).not.toHaveClass("theme-transition--mode-flip");
  });

  it("settles a cancelled sweep rather than stranding whoever waited on it", async () => {
    vi.useFakeTimers();
    transitionTheme("investor", "dark");

    let arrived = false;
    void themeTransitionSettled().then(() => (arrived = true));
    cancelThemeTransition();

    await vi.advanceTimersByTimeAsync(0);
    expect(arrived).toBe(true);
  });
});

describe("switching accounts switches products", () => {
  it("repaints both axes, leaving nothing of the previous identity", () => {
    stubPrefersDark(false);
    applyTheme("student", "dark");
    expect(html().dataset.theme).toBe("studio");
    expect(html()).toHaveClass("dark");

    applyTheme("admin", "system");
    expect(html().dataset.theme).toBe("newsroom");
    expect(html()).not.toHaveClass("dark");
  });
});

describe("the first-paint mode hint", () => {
  it("round-trips a stored mode", () => {
    writeModeHint("dark");
    expect(readModeHint()).toBe("dark");
  });

  it("reads 'system' for an absent or unrecognised hint", () => {
    expect(readModeHint()).toBe("system");
    localStorage.setItem("tessera_color_mode", "sepia");
    expect(readModeHint()).toBe("system");
  });

  it("keeps mode hints optional when browser storage is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("Blocked", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Blocked", "SecurityError"); });
    expect(readModeHint()).toBe("system");
    expect(() => writeModeHint("dark")).not.toThrow();
  });
});

// The role the first paint uses, before /auth/me has answered. Theming only: Clerk's token
// carries no role and the API reads the local row on every request, so a stale or forged hint
// repaints a page and grants nothing.
describe("the stored role hint", () => {
  it("round-trips the role /auth/me answered with", () => {
    writeRoleHint("investor");
    expect(readRoleHint()).toBe("investor");
  });

  it("reads no role when nothing was stored, or after sign-out clears it", () => {
    expect(readRoleHint()).toBeNull();
    writeRoleHint("admin");
    clearRoleHint();
    expect(readRoleHint()).toBeNull();
  });

  it("themes what it read, so a reload never flashes the signed-out product", () => {
    writeRoleHint("investor");
    applyTheme(readRoleHint(), readModeHint());
    expect(html().dataset.theme).toBe("terminal");
  });
});

describe("the browser chrome", () => {
  it("leaves the authored theme-color alone when no --paper resolves", () => {
    // jsdom resolves no custom properties, and an empty content= would blank the
    // address bar — so the authored value has to survive.
    const meta = document.createElement("meta");
    meta.setAttribute("name", "theme-color");
    meta.setAttribute("content", "#faf8f4");
    document.head.append(meta);

    applyTheme("investor", "dark");

    expect(meta.getAttribute("content")).toBe("#faf8f4");
    meta.remove();
  });
});

describe("ThemeSync", () => {
  beforeEach(() => {
    clerkState.isSignedIn = true;
  });

  it("preserves the server palette while identity is pending and storage is blocked", () => {
    applyTheme("investor", "dark");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("Blocked", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Blocked", "SecurityError"); });
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<ThemeSync />);
    expect(html().dataset.theme).toBe("terminal");
    expect(html()).toHaveClass("dark");
  });

  it("preserves the server palette when stale hints can be read but not replaced", () => {
    writeRoleHint("student");
    writeModeHint("light");
    applyTheme("investor", "dark");
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Full", "QuotaExceededError"); });
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<ThemeSync />);
    expect(html().dataset.theme).toBe("terminal");
    expect(html()).toHaveClass("dark");
  });

  it("follows the OS while preserving a pending session's server palette", () => {
    const listeners: Array<() => void> = [];
    let osIsDark = false;
    vi.stubGlobal("matchMedia", vi.fn(() => ({
      get matches() { return osIsDark; },
      addEventListener: (_: string, listener: () => void) => listeners.push(listener),
      removeEventListener: vi.fn(),
    })));
    applyTheme("investor", "system");
    writeRoleHint("student");
    writeModeHint("light");
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));
    renderWithProviders(<ThemeSync />);
    osIsDark = true;
    listeners.forEach((listener) => listener());
    expect(html().dataset.theme).toBe("terminal");
    expect(html()).toHaveClass("dark");
  });

  it("themes from the server's answer, which outranks the role hint and the mode hint", async () => {
    writeRoleHint("investor");
    writeModeHint("light");
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ id: "u1", email: "a@b.c", role: "admin", colorMode: "dark" }),
    );

    renderWithProviders(<ThemeSync />);

    await waitFor(() => expect(html().dataset.theme).toBe("newsroom"));
    expect(html()).toHaveClass("dark");
    // Cached for the next first paint, so the reload does not start light.
    expect(readModeHint()).toBe("dark");
  });

  // Load-bearing: authFetch answers a 401 by navigating to /login, so an
  // unguarded /auth/me from a root-level component is a redirect loop on the
  // login page itself.
  it("asks nothing of the API when nobody is signed in, and ignores a leftover role hint", async () => {
    clerkState.isSignedIn = false;
    writeRoleHint("investor");
    renderWithProviders(<ThemeSync />);

    await waitFor(() => expect(html().dataset.theme).toBe("newsroom"));
    expect(fetch).not.toHaveBeenCalled();
  });

  it("renders nothing", () => {
    const { container } = renderWithProviders(<ThemeSync />);
    expect(container).toBeEmptyDOMElement();
  });

  it("follows the OS while the mode is 'system', and stops following once it is not", async () => {
    const listeners: Array<() => void> = [];
    let osIsDark = false;
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({
        get matches() {
          return osIsDark;
        },
        addEventListener: (_: string, fn: () => void) => listeners.push(fn),
        removeEventListener: vi.fn(),
      })),
    );
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ id: "u1", email: "a@b.c", role: "student", colorMode: "system" }),
    );

    renderWithProviders(<ThemeSync />);
    await waitFor(() => expect(html().dataset.theme).toBe("studio"));
    expect(html()).not.toHaveClass("dark");

    osIsDark = true;
    listeners.forEach((fn) => fn());
    expect(html()).toHaveClass("dark");
  });

  it("does not subscribe to the OS when the mode is an override", async () => {
    const addEventListener = vi.fn();
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener, removeEventListener: vi.fn() })));
    vi.mocked(fetch).mockResolvedValue(
      jsonResponse({ id: "u1", email: "a@b.c", role: "student", colorMode: "light" }),
    );
    // The hint carries the override into the first render, which is what it is for:
    // seeded from 'system' the component would subscribe once and then drop it.
    writeModeHint("light");

    renderWithProviders(<ThemeSync />);

    await waitFor(() => expect(html().dataset.theme).toBe("studio"));
    expect(html()).not.toHaveClass("dark");
    expect(addEventListener).not.toHaveBeenCalled();
  });
});
