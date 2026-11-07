import { describe, expect, it } from "vitest";
import { getQueryClient } from "@/lib/queryClient";

describe("the QueryClient", () => {
  it("is created once in the browser, so a re-render does not drop the cache", () => {
    expect(getQueryClient()).toBe(getQueryClient());
  });
});
