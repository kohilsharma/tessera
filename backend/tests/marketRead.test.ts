import { describe, expect, it } from "vitest";
import { validateMarketRead } from "../src/market/marketRead";

describe("market read", () => {
  it("accepts a cited read and rejects advice-shaped output", () => {
    expect(validateMarketRead(JSON.stringify({ read: "Trading 4.4% above its 50-day average while outlets report the licence change.", citations: ["A1", "A2"] }), new Map([["A1", "article-1"], ["A2", "article-2"]]))).toEqual({
      ok: true,
      read: "Trading 4.4% above its 50-day average while outlets report the licence change.",
      citations: ["A1", "A2"],
    });
    expect(validateMarketRead(JSON.stringify({ read: "Consider accumulating NWD.", citations: ["A1"] }), new Map([["A1", "article-1"]]))).toEqual({
      ok: false,
      code: "prohibited_investor_language",
    });
    expect(validateMarketRead(JSON.stringify({ read: "The licence change caused the price increase.", citations: ["A1"] }), new Map([["A1", "article-1"]]))).toEqual({ ok: false, code: "prohibited_investor_language" });
  });
});
