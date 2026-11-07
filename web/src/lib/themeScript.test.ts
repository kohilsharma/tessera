import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyTheme, COLOR_MODES, MODE_HINT_KEY, ROLE_THEMES, writeModeHint } from "@/lib/theme";
import { setToken } from "@/lib/token";
import { themeScript } from "@/lib/themeScript";

// The "no palette flash" criterion: the inline script is what paints the stored role and
// mode before React hydrates, so it is held to applyTheme() — the reference's own
// first-paint call — for every role and mode, rather than to a copy of its logic.

const html = () => document.documentElement;
const jwt = (role: string) => `h.${btoa(JSON.stringify({ role })).replace(/\+/g, "-").replace(/\//g, "_")}.s`;
const run = () => new Function(themeScript)();

function stubPrefersDark(matches: boolean) {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
}
function state() {
  return { theme: html().dataset.theme, dark: html().classList.contains("dark") };
}
function reset() {
  html().removeAttribute("data-theme");
  html().classList.remove("dark");
}

beforeEach(reset);
afterEach(() => vi.unstubAllGlobals());

describe("the first-paint theme script", () => {
  const roles = [...Object.keys(ROLE_THEMES), null];
  const cases = roles.flatMap((role) => COLOR_MODES.flatMap((mode) => [true, false].map((osDark) => [role, mode, osDark] as const)));

  it.each(cases)("paints role=%s mode=%s osDark=%s exactly as applyTheme does", (role, mode, osDark) => {
    stubPrefersDark(osDark);
    if (role) setToken(jwt(role));
    writeModeHint(mode);

    reset();
    applyTheme(role, mode);
    const expected = state();

    reset();
    run();
    expect(state()).toEqual(expected);
  });

  it("themes a signed-out visitor as newsroom, light, when the OS has no preference", () => {
    stubPrefersDark(false);
    run();
    expect(state()).toEqual({ theme: "newsroom", dark: false });
  });

  it("themes a token with an unknown role, or one that is not a JWT, as signed-out", () => {
    stubPrefersDark(false);
    setToken(jwt("superuser"));
    run();
    expect(html().dataset.theme).toBe("newsroom");
    setToken("not-a-jwt");
    reset();
    run();
    expect(html().dataset.theme).toBe("newsroom");
  });

  it("does not read a role off Object.prototype", () => {
    stubPrefersDark(false);
    setToken(jwt("constructor"));
    run();
    expect(html().dataset.theme).toBe("newsroom");
  });

  it("falls back to 'system' for an unrecognised stored mode", () => {
    stubPrefersDark(true);
    localStorage.setItem(MODE_HINT_KEY, "sepia");
    run();
    expect(html().classList.contains("dark")).toBe(true);
  });

  it("still themes when storage throws", () => {
    stubPrefersDark(false);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    run();
    expect(state()).toEqual({ theme: "newsroom", dark: false });
  });

  it("rewrites theme-color only when --paper resolved", () => {
    stubPrefersDark(false);
    const meta = document.createElement("meta");
    meta.name = "theme-color";
    meta.content = "#faf8f4";
    document.head.append(meta);
    run();
    expect(meta.content).toBe("#faf8f4"); // jsdom resolves no custom property
    vi.spyOn(window, "getComputedStyle").mockReturnValue({ getPropertyValue: () => " #101010 " } as unknown as CSSStyleDeclaration);
    run();
    expect(meta.content).toBe("#101010");
    meta.remove();
  });
});
