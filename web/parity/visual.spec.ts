import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";
import { ROUTES, WIDTHS } from "./routes";

// Reference: Vite on 5173 against Express on 4000. New: Next on 3000 against FastAPI on
// 8000. Each pair runs on its own clone of one restored template (run.sh).
const REFERENCE = process.env.PARITY_REFERENCE_URL ?? "http://localhost:5173";
const NEXT = process.env.PARITY_NEXT_URL ?? "http://localhost:3000";

// Fraction of pixels allowed to differ after pixelmatch's own anti-aliasing tolerance.
// 0 is the goal; the small allowance is for sub-pixel text rasterisation, and a real
// layout change moves far more than this. Override with PARITY_MAX_DIFF_RATIO.
const MAX_DIFF_RATIO = Number(process.env.PARITY_MAX_DIFF_RATIO ?? 0.0005);
const OUT = path.resolve(__dirname, "output");

async function shoot(page: Page, base: string, route: (typeof ROUTES)[number], width: number): Promise<Buffer> {
  await page.setViewportSize({ width, height: 900 });
  await page.goto(base + route.path, { waitUntil: "load" });
  await page.waitForSelector(route.ready);
  await page.evaluate(() => document.fonts.ready);
  // Not waitUntil "networkidle": Next prefetches the routes a <Link> points at, and
  // /login, /register are not ported yet, so the network is never quiet. The ready
  // selector is what says the data has arrived.
  return page.screenshot({
    fullPage: true,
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
        for (const base of [REFERENCE, NEXT]) {
          const context = await browser.newContext({ colorScheme: mode });
          const page = await context.newPage();
          shots.push(await shoot(page, base, route, width));
          themes.push(await page.evaluate(() => document.documentElement.dataset.theme ?? null));
          await context.close();
        }
        // The palette under test is the one that rendered, on both sides.
        expect(themes, "data-theme").toEqual([theme, theme]);

        const [reference, next] = shots.map((buffer) => PNG.sync.read(buffer));
        mkdirSync(OUT, { recursive: true });
        // Different page heights are a layout difference by themselves; pad to compare.
        const w = reference.width;
        const h = Math.max(reference.height, next.height);
        const pad = (png: PNG) => {
          const out = new PNG({ width: w, height: h });
          out.data.fill(255);
          PNG.bitblt(png, out, 0, 0, Math.min(png.width, w), png.height, 0, 0);
          return out;
        };
        const [a, b] = [pad(reference), pad(next)];
        const diff = new PNG({ width: w, height: h });
        const changed = pixelmatch(a.data, b.data, diff.data, w, h, { threshold: 0.1 });
        const ratio = changed / (w * h);

        const summary = { stem, referenceSize: [reference.width, reference.height], nextSize: [next.width, next.height], changed, ratio };
        writeFileSync(path.join(OUT, `${stem}.json`), JSON.stringify(summary, null, 2));
        if (ratio > MAX_DIFF_RATIO || reference.height !== next.height || reference.width !== next.width) {
          writeFileSync(path.join(OUT, `${stem}.reference.png`), PNG.sync.write(reference));
          writeFileSync(path.join(OUT, `${stem}.next.png`), PNG.sync.write(next));
          writeFileSync(path.join(OUT, `${stem}.diff.png`), PNG.sync.write(diff));
        }
        expect(next.height, "page height").toBe(reference.height);
        expect(ratio, `${changed} pixels differ`).toBeLessThanOrEqual(MAX_DIFF_RATIO);
      });
    }
  }
}
