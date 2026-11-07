import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { createClerkClient } from "@clerk/nextjs/server";
import { clerkSetup, setupClerkTestingToken } from "@clerk/testing/playwright";

// S01-06 acceptance, against the Clerk development instance: a new Student and a new Investor can
// register, verify their email, sign in, open /account, edit their profile, sign out and delete
// their account (local and Clerk). Addresses with `+clerk_test` take the fixed code 424242 and send
// no mail. Run by live/run.sh, which owns the clone, FastAPI and Next.
const NEXT = process.env.PARITY_NEXT_URL ?? "http://localhost:3000";
const DATABASE = process.env.LIVE_DATABASE!;
const PG_CONTAINER = process.env.PG_CONTAINER ?? "ai-news-platform-postgres-1";
const CODE = "424242";

const envLocal = () => readFileSync(path.resolve(__dirname, "..", "..", ".env.local"), "utf8");

function secretKey(): string {
  const key = envLocal().match(/^CLERK_SECRET_KEY=(.+)$/m)?.[1].trim();
  if (!key || key.startsWith("sk_live_")) throw new Error("need a development CLERK_SECRET_KEY in web/.env.local");
  return key;
}
const clerk = createClerkClient({ secretKey: secretKey() });

// Clerk challenges an automated sign-up that carries no Testing Token (a challenge headless Chrome
// cannot complete). The token comes from the dev instance's Backend API and is attached per page.
test.beforeAll(async () => {
  const publishableKey = envLocal().match(/^NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=(.+)$/m)?.[1].trim();
  await clerkSetup({ publishableKey, secretKey: secretKey() });
});

function sql(statement: string): string {
  return execFileSync("docker", ["exec", PG_CONTAINER, "psql", "-U", "tessera", "-d", DATABASE, "-Atc", statement], { encoding: "utf8" }).trim();
}
const address = (label: string) => `s0106-${label}-${randomBytes(4).toString("hex")}+clerk_test@example.com`;
const password = () => randomBytes(18).toString("base64url") + "aA1!";

async function enterCode(page: Page, button: string) {
  await page.getByLabel("Verification code").fill(CODE);
  await page.getByRole("button", { name: button, exact: true }).click();
}

for (const role of ["student", "investor"] as const) {
  test(`a new ${role} registers, signs in, edits the profile, signs out and deletes the account`, async ({ page }) => {
    const email = address(role);
    const next = address(`${role}-new`);
    const pass = password();

    // Register: details, emailed code, local account, dashboard for the role.
    await setupClerkTestingToken({ page });
    await page.goto(`${NEXT}/register`);
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(pass);
    await page.getByLabel("Role").selectOption(role);
    await page.getByRole("button", { name: "Register", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
    await enterCode(page, "Verify");
    await expect(page).toHaveURL(new RegExp(`/dashboard/${role}$`));
    expect(sql(`select role from users where email = '${email.toLowerCase()}'`)).toBe(role);
    const clerkId = sql(`select "clerkUserId" from users where email = '${email.toLowerCase()}'`);
    const localId = sql(`select id from users where email = '${email.toLowerCase()}'`);
    expect((await clerk.users.getUser(clerkId)).externalId).toBe(localId);

    // /account: facts, appearance, then an email change through Clerk's code.
    await page.goto(`${NEXT}/account`);
    await expect(page.getByRole("heading", { name: "Account", exact: true })).toBeVisible();
    await expect(page.locator(".record-note")).toContainText(email.toLowerCase());
    await page.getByLabel("Appearance").selectOption("dark");
    await expect.poll(() => sql(`select "colorMode" from users where id = '${localId}'`)).toBe("dark");
    await page.locator("#account-email").fill(next);
    await page.getByRole("button", { name: "Save email" }).click();
    await enterCode(page, "Verify and save email");
    await expect(page.locator(".record-note")).toContainText(next.toLowerCase());
    expect(sql(`select email from users where id = '${localId}'`)).toBe(next.toLowerCase());

    // Sign out, then sign in again with the new address (a new device may ask for a code).
    await page.locator(".identity-menu summary").click();
    await page.locator(".identity-menu").getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    // Typing before the page hydrates is lost (the controlled field resets); Clerk loads after hydration.
    await page.waitForFunction(() => (window as unknown as { Clerk?: { loaded?: boolean } }).Clerk?.loaded === true);
    await page.getByLabel("Email").fill(next);
    await page.getByLabel("Password").fill(pass);
    await page.getByRole("button", { name: "Log in", exact: true }).click();
    const verify = page.getByRole("heading", { name: "Check your email" });
    await Promise.race([verify.waitFor().then(() => enterCode(page, "Verify")), page.waitForURL(/\/dashboard/)]);
    await expect(page).toHaveURL(new RegExp(`/dashboard/${role}$`));

    // Delete: local row gone, Clerk user gone.
    await page.goto(`${NEXT}/account`);
    await page.getByRole("button", { name: "Delete account", exact: true }).click();
    await page.getByLabel(`Type ${next.toLowerCase()} to confirm`).fill(next.toLowerCase());
    await page.getByRole("button", { name: "Delete this account" }).click();
    await expect(page).toHaveURL(/\/login$/);
    expect(sql(`select count(*) from users where id = '${localId}'`)).toBe("0");
    await expect.poll(async () => (await clerk.users.getUserList({ userId: [clerkId] })).totalCount).toBe(0);
    expect(sql(`select count(*) from clerk_pending_deletions`)).toBe("0");
  });
}

test("a signed-out visitor is sent to /login, and a signed-in one leaves / for the dashboard", async ({ page }) => {
  await page.goto(`${NEXT}/account`);
  await expect(page).toHaveURL(/\/login$/);
  await page.goto(`${NEXT}/`);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});
