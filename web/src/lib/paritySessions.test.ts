import { execFileSync } from "node:child_process";
import { afterEach, expect, it, vi } from "vitest";
import { INVESTOR_BRIEF_ID, prepareInvestorBrief, removeInvestorBrief } from "../../parity/sessions";

vi.mock("node:child_process", () => {
  const execFileSync = vi.fn();
  return { execFileSync, default: { execFileSync } };
});
vi.mock("@clerk/nextjs/server", () => ({ createClerkClient: vi.fn() }));

afterEach(() => {
  removeInvestorBrief();
  vi.clearAllMocks();
  vi.unstubAllEnvs();
});

it("leaves a colliding fixture row untouched", () => {
  vi.stubEnv("PARITY_CLONE_A", "fixture_a");
  vi.stubEnv("PARITY_CLONE_B", "fixture_b");
  vi.mocked(execFileSync).mockImplementationOnce(() => { throw new Error("duplicate key"); });
  expect(prepareInvestorBrief).toThrow("duplicate key");
  removeInvestorBrief();
  expect(execFileSync).toHaveBeenCalledTimes(1);
});

it("cleans only its successful insert after the other clone fails", () => {
  vi.stubEnv("PARITY_CLONE_A", "fixture_a");
  vi.stubEnv("PARITY_CLONE_B", "fixture_b");
  vi.mocked(execFileSync).mockReturnValueOnce(`${INVESTOR_BRIEF_ID}\nINSERT 0 1`)
    .mockImplementationOnce(() => { throw new Error("duplicate key"); }).mockReturnValue("");
  expect(prepareInvestorBrief).toThrow("duplicate key");
  removeInvestorBrief();
  expect(execFileSync).toHaveBeenLastCalledWith("docker",
    expect.arrayContaining(["fixture_a", `DELETE FROM intelligence_briefs WHERE id = '${INVESTOR_BRIEF_ID}'`]),
    { encoding: "utf8" });
  expect(execFileSync).toHaveBeenCalledTimes(3);
});
