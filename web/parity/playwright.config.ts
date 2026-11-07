import { defineConfig } from "@playwright/test";

// The servers are started by run.sh (it also makes and drops the database clones), so
// there is no webServer block. Everything that could differ between the two apps for a
// reason other than the code is pinned: locale, timezone, motion, scale factor.
export default defineConfig({
  testDir: ".",
  testMatch: "*.spec.ts",
  testIgnore: "live/**",
  outputDir: "output/results",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  timeout: 60_000,
  use: {
    locale: "en-GB",
    timezoneId: "UTC",
    reducedMotion: "reduce",
    deviceScaleFactor: 1,
    ...(process.env.PARITY_CHROME ? { launchOptions: { executablePath: process.env.PARITY_CHROME } } : {}),
  },
});
