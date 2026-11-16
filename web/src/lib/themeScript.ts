import { COLOR_MODES, MODE_HINT_KEY, ROLE_THEMES, SIGNED_OUT_THEME } from "@/lib/theme";
import type { User } from "@/api/client";
import { ROLE_HINT_KEY } from "@/lib/session";

// The first-paint half of theme.ts, as source for an inline <script> in the root
// layout. The reference calls applyTheme(roleFromToken(), readModeHint()) in main.tsx
// before React mounts; Next renders HTML first, so without this a signed-in Investor
// would see one frame of the Newsroom theme and a dark-mode reader one frame of cream.
//
// It is generated from theme.ts's own tables rather than retyped, and themeScript.test.ts
// runs it against applyTheme() for every role and mode, so the two cannot drift.
// Self-contained on purpose: it runs before any module does. Every read is guarded —
// localStorage throws in some private modes, and a script error here would leave <html>
// on the default theme, which is the flash this exists to prevent.
function scriptForPalette(palette?: { role: string | null; colorMode: string | null }): string {
  return `(function () {
  var html = document.documentElement;
  var themes = ${JSON.stringify(ROLE_THEMES)};
  var modes = ${JSON.stringify(COLOR_MODES)};
  var role = ${JSON.stringify(palette?.role ?? null)};
  var mode = ${JSON.stringify(palette?.colorMode ?? "system")};
  try {
    ${palette ? "" : `role = localStorage.getItem(${JSON.stringify(ROLE_HINT_KEY)});`}
    ${palette ? (palette.role ? `localStorage.setItem(${JSON.stringify(ROLE_HINT_KEY)}, role);` : `localStorage.removeItem(${JSON.stringify(ROLE_HINT_KEY)});`) : ""}
  } catch (e) {}
  try {
    var hint = localStorage.getItem(${JSON.stringify(MODE_HINT_KEY)});
    ${palette?.colorMode ? `localStorage.setItem(${JSON.stringify(MODE_HINT_KEY)}, mode);` : 'if (modes.indexOf(hint) !== -1) mode = hint;'}
  } catch (e) {}
  var dark = mode === "system"
    ? !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches)
    : mode === "dark";
  html.dataset.theme = Object.prototype.hasOwnProperty.call(themes, role) ? themes[role] : ${JSON.stringify(SIGNED_OUT_THEME)};
  html.dataset.colorMode = mode;
  html.classList.toggle("dark", dark);
  var paper = getComputedStyle(html).getPropertyValue("--paper").trim();
  var meta = document.querySelector('meta[name="theme-color"]');
  if (paper && meta) meta.setAttribute("content", paper);
})();`;
}

export const themeScript = scriptForPalette();

// Seed before the shared script and ThemeSync run, including a fresh browser or an account switch.
export function themeScriptForSession(palette: Pick<User, "role" | "colorMode"> | null | undefined): string {
  if (palette === undefined) return themeScript;
  const role = palette && Object.hasOwn(ROLE_THEMES, palette.role) ? palette.role : null;
  const mode = palette && COLOR_MODES.includes(palette.colorMode as typeof COLOR_MODES[number]) ? palette.colorMode : null;
  return scriptForPalette({ role, colorMode: mode });
}
