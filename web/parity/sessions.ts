import { execFileSync } from "node:child_process";
import { createHmac, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { createClerkClient } from "@clerk/nextjs/server";
import type { UserRole } from "../src/api/client";
import type { Mode } from "./routes";

// Signed-in routes need a session on both apps (S01-06). The reference gets a JWT signed with the
// run's JWT_SECRET, as Express issues them. The new app gets a real Clerk session from the dev
// instance: a throwaway Clerk user, linked to the same local Student on clone B, signs in with a
// one-time ticket. The user is deleted when the run ends.
const PG_CONTAINER = process.env.PG_CONTAINER ?? "ai-news-platform-postgres-1";
const EXPRESS_JWT_SECRET = "parity-run-secret";

function psql(database: string, sql: string): string {
  if (!database || database === "tessera") throw new Error("Visual parity requires a disposable database clone");
  return execFileSync("docker", ["exec", PG_CONTAINER, "psql", "-U", "tessera", "-d", database, "-Atc", sql], {
    encoding: "utf8",
  }).trim();
}

const userSql = (role: UserRole) => `select id from users where role = '${role}' and active order by "createdAt", id limit 1`;

export const INVESTOR_BRIEF_ID = "00000000-0000-4000-8000-000000000145";
const investorBriefDatabases = new Set<string>();

export function prepareInvestorBrief(): void {
  for (const database of [process.env.PARITY_CLONE_A!, process.env.PARITY_CLONE_B!]) {
    const inserted = psql(database, `INSERT INTO intelligence_briefs (id, title, note, category, "ownerId", "storyId", "generationRunId", "createdAt", "updatedAt")
      SELECT '${INVESTOR_BRIEF_ID}', 'Investor parity Brief', 'Saved market reporting', s.category,
        (SELECT id FROM users WHERE role = 'investor' AND active ORDER BY "createdAt", id LIMIT 1),
        s.id, g.id, '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z'
      FROM generation_runs g JOIN stories s ON s.id = g."storyId"
      WHERE g.status = 'completed' AND g.lens = 'investor_implication' ORDER BY g.id LIMIT 1
      RETURNING id`);
    if (!inserted.startsWith(INVESTOR_BRIEF_ID)) throw new Error(`No completed Investor analysis in ${database}`);
    investorBriefDatabases.add(database);
  }
}

export function removeInvestorBrief(): void {
  for (const database of investorBriefDatabases) {
    psql(database, `DELETE FROM intelligence_briefs WHERE id = '${INVESTOR_BRIEF_ID}'`);
    investorBriefDatabases.delete(database);
  }
}

/**
 * `{user:<role>}` in a route path is that role's first active user, the same on both clones.
 * `{sql:SELECT ...}` is the first column of the first row, read from clone A (the clones hold the same rows).
 */
export function resolvePath(routePath: string): string {
  return routePath
    .replace(/\{user:(\w+)\}/g, (_, role: UserRole) => psql(process.env.PARITY_CLONE_A!, userSql(role)))
    .replace(/\{sql:(.+?)\}/g, (_, sql: string) => psql(process.env.PARITY_CLONE_A!, sql));
}

export function setAccountMode(role: UserRole, mode: Mode): void {
  for (const database of [process.env.PARITY_CLONE_A!, process.env.PARITY_CLONE_B!]) {
    const id = psql(database, userSql(role));
    if (!id) throw new Error(`No active ${role} in ${database}`);
    psql(database, `update users set "colorMode" = '${mode}' where id = '${id}'`);
  }
}

function signJwt(payload: object): string {
  const part = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const now = Math.floor(Date.now() / 1000);
  const body = `${part({ alg: "HS256", typ: "JWT" })}.${part({ ...payload, iat: now, exp: now + 3600 })}`;
  return `${body}.${createHmac("sha256", EXPRESS_JWT_SECRET).update(body).digest("base64url")}`;
}

/** The token the Vite reference keeps in localStorage for the first Student on clone A. */
export function referenceToken(role: UserRole): string {
  const id = psql(process.env.PARITY_CLONE_A!, userSql(role));
  return signJwt({ sub: id, role });
}

function secretKey(): string {
  if (process.env.CLERK_SECRET_KEY) return process.env.CLERK_SECRET_KEY;
  const env = readFileSync(path.resolve(__dirname, "..", ".env.local"), "utf8");
  const match = env.match(/^CLERK_SECRET_KEY=(.+)$/m);
  if (!match) throw new Error("CLERK_SECRET_KEY is not in web/.env.local");
  return match[1].trim();
}

export class ClerkTestUser {
  private constructor(
    private readonly clerk: ReturnType<typeof createClerkClient>,
    readonly clerkUserId: string,
    private readonly database: string,
  ) {}

  static async create(role: UserRole): Promise<ClerkTestUser> {
    const key = secretKey();
    if (key.startsWith("sk_live_")) throw new Error("refusing to create test users with a production Clerk key");
    const clerk = createClerkClient({ secretKey: key });
    const database = process.env.PARITY_CLONE_B!;
    const localId = psql(database, userSql(role));
    if (!localId) throw new Error(`No active ${role} in ${database}`);
    const user = await clerk.users.createUser({
      emailAddress: [`s0106-visual-${randomBytes(4).toString("hex")}+clerk_test@example.com`],
      password: randomBytes(18).toString("base64url"),
      skipPasswordChecks: true,
    });
    try {
      psql(database, `update users set "clerkUserId" = '${user.id}' where id = '${localId}'`);
    } catch (err) {
      await clerk.users.deleteUser(user.id);
      throw err;
    }
    return new ClerkTestUser(clerk, user.id, database);
  }

  /** A one-time ticket; each browser context needs its own. */
  async ticket(): Promise<string> {
    const { token } = await this.clerk.signInTokens.createSignInToken({ userId: this.clerkUserId, expiresInSeconds: 300 });
    return token;
  }

  async remove(): Promise<void> {
    psql(this.database, `update users set "clerkUserId" = null where "clerkUserId" = '${this.clerkUserId}'`);
    await this.clerk.users.deleteUser(this.clerkUserId);
  }
}
