import { COLOR_MODES, MODE_HINT_KEY, ROLE_THEMES, SIGNED_OUT_THEME } from "@/lib/theme";
import { TOKEN_STORAGE_KEY } from "@/lib/token";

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
export const themeScript = `(function () {
  var html = document.documentElement;
  var themes = ${JSON.stringify(ROLE_THEMES)};
  var modes = ${JSON.stringify(COLOR_MODES)};
  var role = null;
  var mode = "system";
  try {
    var token = localStorage.getItem(${JSON.stringify(TOKEN_STORAGE_KEY)});
    if (token) role = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).role;
  } catch (e) {}
  try {
    var hint = localStorage.getItem(${JSON.stringify(MODE_HINT_KEY)});
    if (modes.indexOf(hint) !== -1) mode = hint;
  } catch (e) {}
  var dark = mode === "system"
    ? !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches)
    : mode === "dark";
  html.dataset.theme = Object.prototype.hasOwnProperty.call(themes, role) ? themes[role] : ${JSON.stringify(SIGNED_OUT_THEME)};
  html.classList.toggle("dark", dark);
  var paper = getComputedStyle(html).getPropertyValue("--paper").trim();
  var meta = document.querySelector('meta[name="theme-color"]');
  if (paper && meta) meta.setAttribute("content", paper);
})();`;
