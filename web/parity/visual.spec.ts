import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import { ROUTES, WIDTHS } from "./routes";
import { ClerkTestUser, prepareInvestorBrief, removeInvestorBrief, referenceToken, resolvePath, setAccountMode } from "./sessions";
import type { UserRole } from "../src/api/client";

// Reference: Vite on 5173 against Express on 4000. New: Next on 3000 against FastAPI on
// 8000. Each pair runs on its own clone of one restored template (run.sh).
const REFERENCE = process.env.PARITY_REFERENCE_URL ?? "http://localhost:5173";
const NEXT = process.env.PARITY_NEXT_URL ?? "http://localhost:3000";

// Fraction of pixels allowed to differ after pixelmatch's own anti-aliasing tolerance.
// 0 is the goal; the small allowance is for sub-pixel text rasterisation, and a real
// layout change moves far more than this. Override with PARITY_MAX_DIFF_RATIO.
const MAX_DIFF_RATIO = Number(process.env.PARITY_MAX_DIFF_RATIO ?? 0.0005);
const OUT = path.resolve(__dirname, "output");

const clerkUsers = new Map<UserRole, ClerkTestUser>();
test.beforeAll(async () => {
  for (const role of new Set(ROUTES.flatMap((route) => route.session ? [route.session] : []))) {
    clerkUsers.set(role, await ClerkTestUser.create(role));
  }
});
test.afterAll(async () => {
  await Promise.all([...clerkUsers.values()].map((user) => user.remove()));
});
test.afterEach(({}, testInfo) => {
  if (ROUTES.some((route) => route.investorBrief && testInfo.title.startsWith(`${route.name} `))) removeInvestorBrief();
});

// Gives the context the session the route asks for, the way each app keeps one.
async function signIn(context: BrowserContext, base: string, role: UserRole): Promise<void> {
  if (base === REFERENCE) {
    const token = referenceToken(role);
    await context.addInitScript((value) => localStorage.setItem("tessera_token", value), token);
    return;
  }
  const ticket = await clerkUsers.get(role)!.ticket();
  const page = await context.newPage();
  await page.goto(`${base}/login`, { waitUntil: "load" });
  await page.waitForFunction(() => (window as unknown as { Clerk?: { loaded?: boolean } }).Clerk?.loaded === true);
  await page.evaluate(async (value) => {
    const clerk = (window as unknown as { Clerk: any }).Clerk;
    const attempt = await clerk.client.signIn.create({ strategy: "ticket", ticket: value });
    await clerk.setActive({ session: attempt.createdSessionId });
  }, ticket);
  await page.close();
}

// Capture a region at its original width at the page origin, outside the sticky header and whatever the reference and the
// new app draw above it differently. Self-contained: Playwright serialises it into the page.
function isolateRegion(element: Element): void {
  const { width, height } = element.getBoundingClientRect();
  Object.assign((element as HTMLElement).style, {
    position: "absolute", top: "0", left: "0", marginTop: "0", width: `${width}px`,
    zIndex: "10000", background: "var(--paper)",
  });
  document.body.append(element);
  window.scrollTo(0, 0);
  const isolated = element.getBoundingClientRect();
  if (isolated.width !== width || isolated.height !== height) throw new Error("Region fixture changed the region size");
}

async function shoot(page: Page, base: string, route: (typeof ROUTES)[number], width: number): Promise<Buffer> {
  await page.setViewportSize({ width, height: 900 });
  // Next's Clerk sign-in warms fonts before the route; Vite's JWT setup does not. Native selects retain
  // cold-font baselines after a face loads, so prepare both contexts on the same control-free page first.
  await page.goto(base + "/status", { waitUntil: "load" });
  await page.evaluate(async () => {
    await Promise.all([...document.fonts].map((face) => face.load().catch(() => undefined)));
    await document.fonts.ready;
  });
  if (route.analysisState) {
    await page.route("**/api/v1/stories/*/analysis*", (request) => request.fulfill({
      status: route.analysisState === "error" ? 500 : 200,
      contentType: "application/json",
      body: route.analysisState === "error" ? JSON.stringify({ error: "Analysis is down" }) : "null",
    }));
  }
  const problems: string[] = [];
  if (route.cleanConsole && base !== REFERENCE) {
    page.on("console", (message) => {
      if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) problems.push(message.text());
    });
    page.on("pageerror", (error) => problems.push(String(error)));
  }
  await page.goto(base + resolvePath(route.path), { waitUntil: "load" });
  await page.waitForSelector(route.ready);
  if (route.session && route.path !== "/status") await page.waitForSelector(".identity-menu");
  if (!route.region) await expect(page.locator("main .state-pending")).toHaveCount(0);
  expect(problems, `${route.name}: console errors on load`).toEqual([]);
  await page.evaluate(async () => {
    // Navigation creates a new FontFaceSet; cached files alone do not load its faces.
    await Promise.all([...document.fonts].map((face) => face.load().catch(() => undefined)));
    await document.fonts.ready;
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  });
  // Not waitUntil "networkidle": Next prefetches the routes a <Link> points at, and some
  // are not ported yet, so the network is never quiet. The ready selector is what says
  // the data has arrived.
  const target = route.region ? page.locator(route.region).first() : page;
  if (route.name.startsWith("story-analysis") && route.region) {
    const panel = page.locator(route.region).first();
    await expect(panel.locator(".state-pending")).toHaveCount(0);
    if (route.session === "admin" && route.analysisState) await expect(panel.getByLabel("Lens")).toBeVisible();
    await panel.evaluate((element) => {
      // These commands belong to S01-15/17/18. Keep the heading, provenance, claims and read states in view.
      for (const button of element.querySelectorAll("button")) {
        if (["Request analysis", "Save analysis", "Make flashcards"].includes(button.textContent?.trim() ?? "")) {
          const actions = button.closest(".record-actions");
          if (actions?.querySelector("label")?.textContent?.trim().startsWith("Lens")) button.remove();
          else actions?.remove();
        }
      }
    });
    await panel.evaluate(isolateRegion);
  }
  if (route.isolate && route.region) await page.locator(route.region).first().evaluate(isolateRegion);
  // Paint Brief rules inside the viewport; Chromium can round offscreen borders differently.
  if (route.name.startsWith("brief-full")) {
    const layout = () => ({
      width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight,
      boxes: [...document.querySelectorAll("main, main *")].map((element) => {
        const { x, y, width, height } = element.getBoundingClientRect();
        return [x, y, width, height];
      }),
    });
    const before = await page.evaluate(layout);
    await page.setViewportSize({ width, height: before.height });
    await page.evaluate(async () => {
      await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    });
    const after = await page.evaluate(layout);
    expect(after, "Full-page paint must preserve the 900px viewport layout").toEqual(before);
  }
  return target.screenshot({
    ...(route.region ? {} : { fullPage: true }),
    animations: "disabled",
    caret: "hide",
    mask: (route.mask ?? []).map((selector) => page.locator(selector)),
    maskColor: "#ff00ff",
  });
}

for (const route of ROUTES) {
  for (const [theme, mode] of route.palettes) {
    for (const width of WIDTHS) {
      test(`${route.name} ${theme}-${mode} at ${width}px`, async ({ browser }) => {
        const stem = `${route.name}-${theme}-${mode}-${width}`;
        const shots: Buffer[] = [];
        const themes: (string | null)[] = [];
        const dark: boolean[] = [];
        if (route.session) setAccountMode(route.session, mode);
        if (route.investorBrief) prepareInvestorBrief();
        for (const base of [REFERENCE, NEXT]) {
          const context = await browser.newContext({ colorScheme: mode });
          if (route.session) await signIn(context, base, route.session);
          const page = await context.newPage();
          shots.push(await shoot(page, base, route, width));
          themes.push(await page.evaluate(() => document.documentElement.dataset.theme ?? null));
          dark.push(await page.evaluate(() => document.documentElement.classList.contains("dark")));
          await context.close();
        }
        // The palette under test is the one that rendered, on both sides.
        expect(themes, "data-theme").toEqual([theme, theme]);
        expect(dark, "rendered light/dark mode").toEqual([mode === "dark", mode === "dark"]);

        const [reference, next] = shots.map((buffer) => PNG.sync.read(buffer));
        mkdirSync(OUT, { recursive: true });
        // Assert the sizes, never crop or pad: a wider or taller page is a layout difference.
        if (reference.width !== next.width || reference.height !== next.height) {
          writeFileSync(path.join(OUT, `${stem}.reference.png`), PNG.sync.write(reference));
          writeFileSync(path.join(OUT, `${stem}.next.png`), PNG.sync.write(next));
        }
        expect(next.width, "page width").toBe(reference.width);
        expect(next.height, "page height").toBe(reference.height);

        const w = reference.width;
        const h = reference.height;
        const diff = new PNG({ width: w, height: h });
        const changed = pixelmatch(reference.data, next.data, diff.data, w, h, { threshold: 0.1 });
        const ratio = changed / (w * h);

        const summary = { stem, referenceSize: [reference.width, reference.height], nextSize: [next.width, next.height], changed, ratio };
        writeFileSync(path.join(OUT, `${stem}.json`), JSON.stringify(summary, null, 2));
        if (ratio > MAX_DIFF_RATIO) {
          writeFileSync(path.join(OUT, `${stem}.reference.png`), PNG.sync.write(reference));
          writeFileSync(path.join(OUT, `${stem}.next.png`), PNG.sync.write(next));
          writeFileSync(path.join(OUT, `${stem}.diff.png`), PNG.sync.write(diff));
        }
        expect(ratio, `${changed} pixels differ`).toBeLessThanOrEqual(MAX_DIFF_RATIO);
      });
    }
  }
}
