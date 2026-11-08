import { describe, expect, it, vi } from "vitest";
import { clerkHasLoaded, expectClerkLoad, getSessionToken } from "@/lib/session";

// Module state is shared across tests in a file, so this file keeps to the one sequence that matters:
// before the signal there is no waiting, after expectClerkLoad() a read waits until Clerk has loaded.
describe("getSessionToken", () => {
  it("answers null at once when Clerk is not expected on the page", async () => {
    await expect(getSessionToken()).resolves.toBeNull();
  });

  it("waits for Clerk to load once it is expected, then reads the session token", async () => {
    expectClerkLoad();
    let answer: string | null | undefined;
    const pending = getSessionToken().then((token) => (answer = token));

    await Promise.resolve();
    expect(answer).toBeUndefined(); // still waiting: window.Clerk is not up

    vi.stubGlobal("Clerk", { loaded: true, session: { getToken: async () => "tok" } });
    clerkHasLoaded();
    await pending;
    expect(answer).toBe("tok");
    vi.unstubAllGlobals();
  });
});
