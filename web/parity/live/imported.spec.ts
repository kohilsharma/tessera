import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { clerkSetup, setupClerkTestingToken } from "@clerk/testing/playwright";

// S01-07 acceptance: accounts imported with `tessera import-users` sign in with their OLD password and
// reach the same local row (same UUID, role, owned rows). Run by live/run-import.sh against a clone
// that was imported into the dev instance; LIVE_IMPORTED is "email:role,email:role".
const NEXT = process.env.PARITY_NEXT_URL ?? "http://localhost:3000";
const DATABASE = process.env.LIVE_DATABASE!;
const PG_CONTAINER = process.env.PG_CONTAINER ?? "ai-news-platform-postgres-1";
const PASSWORD = process.env.LIVE_OLD_PASSWORD ?? "tessera-demo";
const CODE = "424242";
const accounts = (process.env.LIVE_IMPORTED ?? "").split(",").filter(Boolean).map((pair) => pair.split(":") as [string, string]);

const envLocal = () => readFileSync(path.resolve(__dirname, "..", "..", ".env.local"), "utf8");
const sql = (statement: string) =>
  execFileSync("docker", ["exec", PG_CONTAINER, "psql", "-U", "tessera", "-d", DATABASE, "-Atc", statement], { encoding: "utf8" }).trim();
const snapshot = (email: string) =>
  sql(
    `select id, role, active, (select count(*) from intelligence_briefs where "ownerId" = u.id), ` +
      `(select count(*) from flashcards where "ownerId" = u.id), (select count(*) from watchlist_items where "ownerId" = u.id) ` +
      `from users u where email = '${email}'`,
  );

test.beforeAll(async () => {
  const secretKey = envLocal().match(/^CLERK_SECRET_KEY=(.+)$/m)?.[1].trim();
  if (!secretKey || secretKey.startsWith("sk_live_")) throw new Error("need a development CLERK_SECRET_KEY in web/.env.local");
  await clerkSetup({ publishableKey: envLocal().match(/^NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=(.+)$/m)?.[1].trim(), secretKey });
});

for (const [email, role] of accounts) {
  test(`imported ${role} signs in with the old password and reaches the same local account`, async ({ page }) => {
    const before = snapshot(email);
    await setupClerkTestingToken({ page });
    await page.goto(`${NEXT}/login`);
    await page.waitForFunction(() => (window as unknown as { Clerk?: { loaded?: boolean } }).Clerk?.loaded === true);
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Log in", exact: true }).click();
    // The address is reserved (unverified), so a new device may be asked for the test code.
    const verify = page.getByRole("heading", { name: "Check your email" });
    await Promise.race([
      verify.waitFor().then(async () => {
        await page.getByLabel("Verification code").fill(CODE);
        await page.getByRole("button", { name: "Verify", exact: true }).click();
      }),
      page.waitForURL(/\/dashboard/),
    ]);
    await expect(page).toHaveURL(new RegExp(`/dashboard/${role}$`));
    const me = await page.evaluate(async () => {
      const clerk = (window as unknown as { Clerk: any }).Clerk;
      const response = await fetch("/api/v1/auth/me", { headers: { Authorization: `Bearer ${await clerk.session.getToken()}` } });
      return { status: response.status, body: await response.json() };
    });
    const [id, localRole, active, briefs, cards, watch] = before.split("|");
    expect(me.status).toBe(200);
    expect(me.body).toMatchObject({ id, role: localRole, email });
    expect(localRole).toBe(role);
    console.log(`${role}: signed in as ${me.body.id} (role ${me.body.role}); owns ${briefs} briefs, ${cards} flashcards, ${watch} watchlist items; active=${active}`);
    expect(snapshot(email)).toBe(before);
  });
}
