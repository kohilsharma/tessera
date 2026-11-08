import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  testMatch: "*.spec.ts",
  outputDir: "../output/live-results",
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  timeout: 120_000,
  expect: { timeout: 20_000 },
  use: { ...(process.env.PARITY_CHROME ? { launchOptions: { executablePath: process.env.PARITY_CHROME } } : {}) },
});
