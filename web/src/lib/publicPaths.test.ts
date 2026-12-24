import { describe, expect, it } from "vitest";
import { isPublic } from "./publicPaths";

describe("public paths", () => {
  it.each([
    ["/", true],
    ["/status", true],
    ["/status/x", true],
    ["/login", true],
    ["/login/factor-one", true],
    ["/register", true],
    ["/register/verify", true],
    ["/terms", true],
    ["/termsx", false],
    ["/dashboard", false],
    ["/stories/123", false],
    ["/statusx", true],
    ["/loginx", true],
    ["/registerx", true],
    ["/other", false],
  ])("%s is public: %s", (pathname, expected) => {
    expect(isPublic(pathname)).toBe(expected);
  });
});
