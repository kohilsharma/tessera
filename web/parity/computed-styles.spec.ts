import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

// "Tailwind installed, and shown not to change computed styles on the ported pages."
//
// Needs only the built Next app (`npm run build && npx next start --port 3000`); /api/v1/health
// is answered here with a fixed body, so no backend runs. For each page it dumps every
// element's full computed style three ways:
//   shipped      the page as built, with tailwind.css in it
//   no-tailwind  the same page with every rule Tailwind emitted (the @layer blocks) deleted
//   preflight    the shipped page plus Tailwind's preflight, which is what
//                `@import "tailwindcss"` would add
// shipped must equal no-tailwind, exactly. preflight is expected to differ: the count is
// printed, and is the reason tailwind.css leaves preflight out.

const NEXT = process.env.PARITY_NEXT_URL ?? "http://localhost:3000";
const PREFLIGHT = readFileSync(path.resolve(__dirname, "../node_modules/tailwindcss/preflight.css"), "utf8");
const PAGES = ["/", "/status"];

type Dump = Record<string, string>[];

async function load(page: Page, route: string) {
  await page.route("**/api/v1/health", (r) =>
    r.fulfill({ json: { status: "ok", db: "ok", timestamp: "2026-11-07T10:00:00.000Z" } }),
  );
  await page.setViewportSize({ width: 1050, height: 900 });
  await page.goto(NEXT + route, { waitUntil: "load" });
  await page.waitForSelector("main h1");
  // ClerkProvider adds nodes once clerk-js has loaded (S01-06); dumping before that would compare
  // two different documents. Without network clerk-js never loads, so the wait gives up quietly.
  await page
    .waitForFunction(() => (window as unknown as { Clerk?: { loaded?: boolean } }).Clerk?.loaded === true, undefined, { timeout: 15_000 })
    .catch(() => {});
  await page.evaluate(() => document.fonts.ready);
  await page.waitForSelector("next-route-announcer", { state: "attached" });
}

const dump = (page: Page): Promise<Dump> =>
  page.evaluate(() =>
    [...document.querySelectorAll("*:not([data-parity-probe])")].map((el) => {
      const style = getComputedStyle(el);
      const out: Record<string, string> = { __el: el.tagName + "." + el.className };
      for (const name of style) out[name] = style.getPropertyValue(name);
      return out;
    }),
  );

function differences(a: Dump, b: Dump): string[] {
  const out: string[] = [];
  if (a.length !== b.length) return [`element count ${a.length} vs ${b.length}`];
  a.forEach((el, i) => {
    for (const key of Object.keys(el)) {
      if (el[key] !== b[i][key]) out.push(`${el.__el} ${key}: ${el[key]} -> ${b[i][key]}`);
    }
  });
  return out;
}

for (const route of PAGES) {
  test(`tailwind changes no computed style on ${route}`, async ({ page }) => {
    await load(page, route);
    const shipped = await dump(page);

    const tailwindRules = await page.evaluate(() => {
      let removed = 0;
      for (const sheet of document.styleSheets) {
        let rules: CSSRuleList;
        try { rules = sheet.cssRules; } catch { continue; }
        for (let i = rules.length - 1; i >= 0; i--) {
          const rule = rules[i];
          const text = rule.cssText;
          if (rule instanceof CSSLayerBlockRule || rule instanceof CSSLayerStatementRule || text.startsWith("@layer")) {
            sheet.deleteRule(i);
            removed++;
          }
        }
      }
      return removed;
    });
    const without = await dump(page);
    console.log(`${route}: removed ${tailwindRules} Tailwind layer rules`);
    expect(differences(shipped, without), "shipped vs no-tailwind").toEqual([]);

    // The measurement behind leaving preflight out.
    // In @layer base, where `@import "tailwindcss"` puts it: unlayered it would beat the
    // reference stylesheet outright, which is not what the real import does.
    const probe = await page.addStyleTag({ content: `@layer base {\n${PREFLIGHT}\n}` });
    await probe.evaluate((el) => (el as Element).setAttribute("data-parity-probe", ""));
    const withPreflight = await dump(page);
    const changed = differences(without, withPreflight);
    console.log(`${route}: preflight would change ${changed.length} computed properties, e.g. ${changed.slice(0, 3).join(" | ")}`);
    expect(changed.length, "preflight is not a no-op, which is why it is off").toBeGreaterThan(0);
  });
}
