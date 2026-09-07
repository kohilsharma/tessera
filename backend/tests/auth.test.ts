import "reflect-metadata";
import bcrypt from "bcryptjs";
import { describe, expect, it } from "vitest";
import request from "supertest";
import { createApp } from "../src/app";
import { AppDataSource } from "../src/data-source";
import { User } from "../src/entities/User";
import { IntelligenceBrief } from "../src/entities/IntelligenceBrief";
import { Story } from "../src/entities/Story";
import { Flashcard } from "../src/entities/Flashcard";
import { WatchlistItem } from "../src/entities/WatchlistItem";
import { signToken } from "../src/auth/jwt";
import { setupTestDb } from "./setupTestDb";

setupTestDb();

const app = () => createApp();

describe("POST /api/v1/auth/register", () => {
  it("registers a new Student and returns a token", async () => {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "student@example.com", password: "correct-horse", role: "student" });

    expect(res.status).toBe(201);
    expect(res.body.token).toEqual(expect.any(String));
    expect(res.body.user).toMatchObject({ email: "student@example.com", role: "student" });
    expect(res.body.user.passwordHash).toBeUndefined();
  });

  it("accepts email + password alone, defaulting to the Student role", async () => {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "no-role@example.com", password: "correct-horse" });

    expect(res.status).toBe(201);
    expect(res.body.user).toMatchObject({ email: "no-role@example.com", role: "student" });
  });

  it("stores the email lowercased, so case cannot duplicate an account", async () => {
    const created = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "MixedCase@Example.com", password: "correct-horse" });

    expect(created.status).toBe(201);
    expect(created.body.user.email).toBe("mixedcase@example.com");

    const again = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "mixedcase@example.com", password: "correct-horse" });

    expect(again.status).toBe(422);
  });

  it("rejects a duplicate email with 422", async () => {
    await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "dupe@example.com", password: "correct-horse", role: "student" });

    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "dupe@example.com", password: "another-password", role: "investor" });

    expect(res.status).toBe(422);
  });

  it("answers concurrent duplicate registrations with 201 + 422, not a crash", async () => {
    const send = () =>
      request(app())
        .post("/api/v1/auth/register")
        .send({ email: "race@example.com", password: "correct-horse", role: "student" });

    const statuses = (await Promise.all([send(), send()])).map((res) => res.status).sort();

    expect(statuses).toEqual([201, 422]);
  });

  it("rejects an invalid email with 422", async () => {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "not-an-email", password: "correct-horse", role: "student" });

    expect(res.status).toBe(422);
  });

  it("rejects a weak password with 422", async () => {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "weak@example.com", password: "short", role: "student" });

    expect(res.status).toBe(422);
  });

  it("rejects an invalid role with 422", async () => {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "admin-attempt@example.com", password: "correct-horse", role: "admin" });

    expect(res.status).toBe(422);
  });
});

describe("POST /api/v1/auth/login", () => {
  it("logs in with correct credentials and returns a token", async () => {
    await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "login-ok@example.com", password: "correct-horse", role: "investor" });

    const res = await request(app())
      .post("/api/v1/auth/login")
      .send({ email: "login-ok@example.com", password: "correct-horse" });

    expect(res.status).toBe(200);
    expect(res.body.token).toEqual(expect.any(String));
    expect(res.body.user).toMatchObject({ email: "login-ok@example.com", role: "investor" });
  });

  it("logs in regardless of the case the email is typed in", async () => {
    await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "case-login@example.com", password: "correct-horse" });

    const res = await request(app())
      .post("/api/v1/auth/login")
      .send({ email: "Case-Login@Example.com", password: "correct-horse" });

    expect(res.status).toBe(200);
  });

  it("rejects wrong password with 401", async () => {
    await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "login-bad@example.com", password: "correct-horse", role: "student" });

    const res = await request(app())
      .post("/api/v1/auth/login")
      .send({ email: "login-bad@example.com", password: "wrong-password" });

    expect(res.status).toBe(401);
  });

  it("rejects an unknown email with 401", async () => {
    const res = await request(app())
      .post("/api/v1/auth/login")
      .send({ email: "nobody@example.com", password: "correct-horse" });

    expect(res.status).toBe(401);
  });
});

describe("GET /api/v1/auth/me", () => {
  it("rejects a request with no token with 401", async () => {
    const res = await request(app()).get("/api/v1/auth/me");
    expect(res.status).toBe(401);
  });

  it("rejects a malformed token with 401", async () => {
    const res = await request(app()).get("/api/v1/auth/me").set("Authorization", "Bearer not-a-jwt");
    expect(res.status).toBe(401);
  });

  it("rejects an expired token with 401", async () => {
    // Signed through the real signing path, so this fails only on expiry — not
    // on a signature mismatch from a secret the test invented.
    const expired = signToken({ sub: "00000000-0000-0000-0000-000000000000", role: "student" }, "-1s");

    const res = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${expired}`);

    expect(res.status).toBe(401);
    expect(res.body.error).toBe("Invalid or expired token");
  });

  it("rejects a valid token whose user has been deleted with 401", async () => {
    const orphan = signToken({ sub: "00000000-0000-0000-0000-000000000000", role: "student" });

    const res = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${orphan}`);

    expect(res.status).toBe(401);
  });

  it("returns the current user for a valid token", async () => {
    const registerRes = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "me@example.com", password: "correct-horse", role: "student" });

    const res = await request(app())
      .get("/api/v1/auth/me")
      .set("Authorization", `Bearer ${registerRes.body.token}`);

    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ email: "me@example.com", role: "student" });
  });

  it("reports a new account as following the reader's own colour scheme", async () => {
    const registerRes = await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "fresh-mode@example.com", password: "correct-horse" });

    expect(registerRes.body.user.colorMode).toBe("system");

    const res = await request(app())
      .get("/api/v1/auth/me")
      .set("Authorization", `Bearer ${registerRes.body.token}`);

    expect(res.body.colorMode).toBe("system");
  });
});

describe("PATCH /api/v1/auth/me", () => {
  async function accountFor(email: string, role = "student") {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email, password: "correct-horse", role });
    return res.body.token as string;
  }

  it("rejects a request with no token with 401", async () => {
    const res = await request(app()).patch("/api/v1/auth/me").send({ colorMode: "dark" });
    expect(res.status).toBe(401);
  });

  it("stores the light/dark override and hands it back", async () => {
    const token = await accountFor("mode-set@example.com");

    const patched = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ colorMode: "dark" });

    expect(patched.status).toBe(200);
    expect(patched.body).toMatchObject({ email: "mode-set@example.com", colorMode: "dark" });

    // Read back through the other route: the override is on the row, not in a
    // response the client happened to keep.
    const me = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${token}`);
    expect(me.body.colorMode).toBe("dark");
  });

  it("takes 'system' back, so an override can be released", async () => {
    const token = await accountFor("mode-release@example.com");

    await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ colorMode: "light" });
    const released = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ colorMode: "system" });

    expect(released.status).toBe(200);
    expect(released.body.colorMode).toBe("system");
  });

  it("rejects a mode outside the three with 422, leaving the stored one alone", async () => {
    const token = await accountFor("mode-bad@example.com");

    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ colorMode: "sepia" });

    expect(res.status).toBe(422);
    const me = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${token}`);
    expect(me.body.colorMode).toBe("system");
  });

  // The theme is a property of who you are (DESIGN.md §3, #75). Enforced here
  // rather than only hidden in the UI, and refused out loud rather than dropped
  // in silence — a PATCH that ignores a field it was sent is the defect spec §6
  // files against PATCH /briefs.
  it("refuses to change the role, so a reader cannot pick their own theme", async () => {
    const token = await accountFor("theme-grab@example.com");

    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ colorMode: "dark", role: "admin" });

    expect(res.status).toBe(422);
    const me = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${token}`);
    expect(me.body).toMatchObject({ role: "student", colorMode: "system" });
  });
});

// Shared by the admin-management, deletion and guard describes: a row saved
// straight through the repository, at a cost bcrypt can live with in tests.
async function createUser(email: string, role: "student" | "investor" | "admin" = "student") {
  return AppDataSource.getRepository(User).save({
    email,
    passwordHash: await bcrypt.hash("correct-horse", 4),
    role,
  });
}

describe("Admin user management", () => {
  async function adminToken() {
    const admin = await createUser(`admin-${Date.now()}-${Math.random()}@example.com`, "admin");
    return signToken({ sub: admin.id, role: admin.role });
  }

  it("requires an Admin for list, detail and update", async () => {
    const student = await createUser("manage-student@example.com");
    const studentToken = signToken({ sub: student.id, role: student.role });
    const target = await createUser("manage-target@example.com");
    expect((await request(app()).get("/api/v1/admin/users")).status).toBe(401);
    expect((await request(app()).get("/api/v1/admin/users").set("Authorization", `Bearer ${studentToken}`)).status).toBe(403);
    expect((await request(app()).get(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${studentToken}`)).status).toBe(403);
    expect((await request(app()).patch(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${studentToken}`).send({ active: false })).status).toBe(403);
    expect((await request(app()).get("/api/v1/admin/users/not-a-uuid").set("Authorization", `Bearer ${await adminToken()}`)).status).toBe(404);
  });

  it("lists bounded, filtered users and opens one", async () => {
    const admin = await adminToken();
    const target = await createUser("filter-target@example.com", "investor");
    await createUser("filter-other@example.com", "student");
    await AppDataSource.getRepository(User).update({ id: target.id }, { active: false });

    const listed = await request(app())
      .get("/api/v1/admin/users?role=investor&active=false&q=target&pageSize=1")
      .set("Authorization", `Bearer ${admin}`);
    expect(listed.status).toBe(200);
    expect(listed.body).toMatchObject({ page: 1, pageSize: 1, total: 1, totalPages: 1 });
    expect(listed.body.items[0]).toMatchObject({ id: target.id, email: target.email, role: "investor", active: false });
    expect(listed.body.items[0].passwordHash).toBeUndefined();

    const detail = await request(app()).get(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${admin}`);
    expect(detail.status).toBe(200);
    expect(detail.body).toMatchObject({ id: target.id, active: false, createdAt: expect.any(String) });
  });

  it("changes roles and reversibly deactivates accounts", async () => {
    const admin = await adminToken();
    const target = await createUser("role-target@example.com");
    const changed = await request(app())
      .patch(`/api/v1/admin/users/${target.id}`)
      .set("Authorization", `Bearer ${admin}`)
      .send({ role: "investor", active: false });
    expect(changed.status).toBe(200);
    expect(changed.body).toMatchObject({ role: "investor", active: false });

    const blocked = await request(app()).post("/api/v1/auth/login").send({ email: target.email, password: "correct-horse" });
    expect(blocked.status).toBe(403);
    expect(blocked.body.error).toBe("This account is deactivated");
    const existingToken = signToken({ sub: target.id, role: target.role });
    const tokenRefusal = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${existingToken}`);
    expect(tokenRefusal.status).toBe(401);
    expect(tokenRefusal.body.error).toBe("This account is deactivated");

    const restored = await request(app())
      .patch(`/api/v1/admin/users/${target.id}`)
      .set("Authorization", `Bearer ${admin}`)
      .send({ active: true });
    expect(restored.status).toBe(200);
    expect(restored.body.active).toBe(true);
    expect((await request(app()).post("/api/v1/auth/login").send({ email: target.email, password: "correct-horse" })).status).toBe(200);
  });

  it("refuses malformed updates", async () => {
    const admin = await adminToken();
    const target = await createUser("invalid-target@example.com");
    expect((await request(app()).patch(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${admin}`).send({ role: "nope" })).status).toBe(422);
    expect((await request(app()).patch(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${admin}`).send({ active: "no" })).status).toBe(422);
  });
});

describe("PATCH /api/v1/auth/me — email and password", () => {
  async function accountFor(email: string) {
    const res = await request(app())
      .post("/api/v1/auth/register")
      .send({ email, password: "correct-horse" });
    return res.body.token as string;
  }

  it("changes the email, normalized to lowercase, and reads it back", async () => {
    const token = await accountFor("rename@example.com");

    const patched = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ email: "Renamed@Example.com" });

    expect(patched.status).toBe(200);
    expect(patched.body.email).toBe("renamed@example.com");
    const me = await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${token}`);
    expect(me.body.email).toBe("renamed@example.com");
    // The old address no longer logs in; the new one does. The token still
    // works, because it carries sub and role and neither changed.
    expect((await request(app()).post("/api/v1/auth/login").send({ email: "rename@example.com", password: "correct-horse" })).status).toBe(401);
    expect((await request(app()).post("/api/v1/auth/login").send({ email: "renamed@example.com", password: "correct-horse" })).status).toBe(200);
  });

  it("answers an email collision with 409, not a constraint 500", async () => {
    const token = await accountFor("rename-clash@example.com");
    await request(app())
      .post("/api/v1/auth/register")
      .send({ email: "rename-taken@example.com", password: "correct-horse" });

    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ email: "rename-taken@example.com" });

    expect(res.status).toBe(409);
    expect(res.body.error).toBe("Email is already registered");
  });

  it("rejects a malformed email with 422", async () => {
    const token = await accountFor("rename-bad@example.com");
    expect((await request(app()).patch("/api/v1/auth/me").set("Authorization", `Bearer ${token}`).send({ email: "not-an-email" })).status).toBe(422);
  });

  it("changes the password when the current one verifies, and only then", async () => {
    const token = await accountFor("repass@example.com");

    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ currentPassword: "correct-horse", newPassword: "a-better-horse" });

    expect(res.status).toBe(200);
    expect((await request(app()).post("/api/v1/auth/login").send({ email: "repass@example.com", password: "correct-horse" })).status).toBe(401);
    expect((await request(app()).post("/api/v1/auth/login").send({ email: "repass@example.com", password: "a-better-horse" })).status).toBe(200);
  });

  it("answers a wrong current password with 401, leaving both secrets alone", async () => {
    const token = await accountFor("repass-wrong@example.com");

    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ currentPassword: "wrong-password", newPassword: "a-better-horse", email: "moved@example.com" });

    expect(res.status).toBe(401);
    expect((await request(app()).post("/api/v1/auth/login").send({ email: "repass-wrong@example.com", password: "correct-horse" })).status).toBe(200);
    expect((await request(app()).post("/api/v1/auth/login").send({ email: "moved@example.com", password: "correct-horse" })).status).toBe(401);
  });

  it("refuses a new password sent without the current one", async () => {
    const token = await accountFor("repass-missing@example.com");
    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ newPassword: "a-better-horse" });

    expect(res.status).toBe(422);
    expect(res.body.error).toBe("Changing your password requires your current one");
  });

  it("refuses a too-short new password with 422", async () => {
    const token = await accountFor("repass-short@example.com");
    const res = await request(app())
      .patch("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ currentPassword: "correct-horse", newPassword: "short" });

    expect(res.status).toBe(422);
  });
});

describe("Account deletion", () => {
  it("deletes the caller's account with their password, and everything owned goes with it", async () => {
    const user = await createUser("self-delete@example.com");
    const briefs = AppDataSource.getRepository(IntelligenceBrief);
    const flashcards = AppDataSource.getRepository(Flashcard);
    const watchlist = AppDataSource.getRepository(WatchlistItem);
    // A Brief is one Story plus the generation it froze (chapter 04), so the owned
    // row needs a Story to stand on. The Story outlives the account: only the
    // Brief is the user's.
    const story = await AppDataSource.getRepository(Story).save({
      slug: "self-delete-brief-story",
      title: "A Story to own a Brief on",
      summary: null,
      category: "technology",
      firstSeenAt: new Date("2026-01-02T00:00:00Z"),
      lastSeenAt: new Date("2026-01-02T00:00:00Z"),
    });
    await briefs.save({ title: "Owned brief", category: "technology", ownerId: user.id, storyId: story.id });
    await flashcards.save({ ownerId: user.id, question: "Who owns this card?", dueAt: new Date() });
    await watchlist.save({ ownerId: user.id, kind: "ticker", value: "NVDA" });
    const token = signToken({ sub: user.id, role: user.role });

    expect((await request(app()).delete("/api/v1/auth/me").set("Authorization", `Bearer ${token}`).send({ currentPassword: "wrong-password" })).status).toBe(401);
    expect((await request(app()).delete("/api/v1/auth/me").set("Authorization", `Bearer ${token}`).send({})).status).toBe(422);

    const res = await request(app())
      .delete("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ currentPassword: "correct-horse" });

    expect(res.status).toBe(204);
    // All four rows gone, and nothing threw on a constraint.
    expect(await AppDataSource.getRepository(User).count({ where: { email: "self-delete@example.com" } })).toBe(0);
    expect(await briefs.count({ where: { ownerId: user.id } })).toBe(0);
    expect(await flashcards.count({ where: { ownerId: user.id } })).toBe(0);
    expect(await watchlist.count({ where: { ownerId: user.id } })).toBe(0);
    // The token the deleted account still holds is now worthless.
    expect((await request(app()).get("/api/v1/auth/me").set("Authorization", `Bearer ${token}`)).status).toBe(401);
  });

  it("lets an admin delete another account, but not their own through the admin route", async () => {
    const admin = await createUser("deleting-admin@example.com", "admin");
    const adminTokenValue = signToken({ sub: admin.id, role: admin.role });
    const target = await createUser("admin-deleted@example.com");

    const selfRefusal = await request(app())
      .delete(`/api/v1/admin/users/${admin.id}`)
      .set("Authorization", `Bearer ${adminTokenValue}`);
    expect(selfRefusal.status).toBe(422);

    const res = await request(app())
      .delete(`/api/v1/admin/users/${target.id}`)
      .set("Authorization", `Bearer ${adminTokenValue}`);
    expect(res.status).toBe(204);
    expect(await AppDataSource.getRepository(User).count({ where: { email: "admin-deleted@example.com" } })).toBe(0);
    expect((await request(app()).delete(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${adminTokenValue}`)).status).toBe(404);
  });

  it("requires an admin, and a valid id", async () => {
    const admin = await createUser("delete-guard-admin@example.com", "admin");
    const token = signToken({ sub: admin.id, role: admin.role });
    const student = await createUser("delete-guard-student@example.com");
    const studentToken = signToken({ sub: student.id, role: student.role });

    expect((await request(app()).delete(`/api/v1/admin/users/${student.id}`).set("Authorization", `Bearer ${studentToken}`)).status).toBe(403);
    expect((await request(app()).delete("/api/v1/admin/users/not-a-uuid").set("Authorization", `Bearer ${token}`)).status).toBe(404);
  });
});

describe("The last active admin guard", () => {
  it("refuses every path that would strand an install with one active admin", async () => {
    // Earlier describes leave their admins behind, so the solo state is made
    // rather than assumed: every other active admin is deactivated first.
    await AppDataSource.getRepository(User).update({ role: "admin", active: true }, { active: false });
    const solo = await createUser("solo-admin@example.com", "admin");
    const token = signToken({ sub: solo.id, role: solo.role });

    const demote = await request(app())
      .patch(`/api/v1/admin/users/${solo.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ role: "student" });
    expect(demote.status).toBe(409);
    expect(demote.body.error).toContain("last active admin");

    const deactivate = await request(app())
      .patch(`/api/v1/admin/users/${solo.id}`)
      .set("Authorization", `Bearer ${token}`)
      .send({ active: false });
    expect(deactivate.status).toBe(409);

    const selfDelete = await request(app())
      .delete("/api/v1/auth/me")
      .set("Authorization", `Bearer ${token}`)
      .send({ currentPassword: "correct-horse" });
    expect(selfDelete.status).toBe(409);

    // Nothing was written by any of the refusals.
    const after = await AppDataSource.getRepository(User).findOneByOrFail({ id: solo.id });
    expect(after).toMatchObject({ role: "admin", active: true });
  });

  it("allows all three once a second active admin exists", async () => {
    const caller = await createUser("paired-admin@example.com", "admin");
    const callerToken = signToken({ sub: caller.id, role: caller.role });
    const target = await createUser("paired-target@example.com", "admin");
    const targetToken = signToken({ sub: target.id, role: target.role });

    expect((await request(app()).patch(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${callerToken}`).send({ role: "student" })).status).toBe(200);
    expect((await request(app()).patch(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${callerToken}`).send({ role: "admin", active: false })).status).toBe(200);
    expect((await request(app()).patch(`/api/v1/admin/users/${target.id}`).set("Authorization", `Bearer ${callerToken}`).send({ active: true })).status).toBe(200);
    expect((await request(app()).delete("/api/v1/auth/me").set("Authorization", `Bearer ${targetToken}`).send({ currentPassword: "correct-horse" })).status).toBe(204);
  });
});
