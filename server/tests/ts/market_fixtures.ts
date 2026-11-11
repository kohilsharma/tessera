// Writes server/tests/fixtures/ts_market.json: inputs and the values the reference TS code returns for them (S01-16).
// Run:
//   cd backend && NODE_ENV=test npx tsx ../server/tests/ts/market_fixtures.ts
// Nothing here is computed by the Python port; test_market.py only reads the file.
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { relativeStrengthIndex, simpleMovingAverage, volatility } from "../../../backend/src/market/indicators";
import { normalizeTicker } from "../../../backend/src/market/MarketProvider";
import { MockMarketProvider } from "../../../backend/src/market/MockMarketProvider";
import { validateMarketRead } from "../../../backend/src/market/marketRead";

const WILDER = [
  44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41,
  46.22, 45.64, 46.21, 46.25, 45.71, 46.45, 45.78, 45.35, 44.03, 44.18, 44.22, 44.57, 43.42, 42.66, 43.13,
];

async function main() {
  const mock = new MockMarketProvider();
  const tickers = ["AAPL", "NVDA", "BRK.B", "A", "GOOGL", "MSFT", "TSLA", "ZZZZZZZ", "BF-B", "NWD"];
  const quotes = await mock.quotes(tickers);
  const series: Record<string, unknown> = {};
  const indicators: Record<string, unknown> = {};
  for (const ticker of tickers) {
    const bars = await mock.dailySeries(ticker);
    const closes = bars.map((bar) => bar.adjClose);
    series[ticker] = bars;
    indicators[ticker] = { sma50: simpleMovingAverage(closes, 50), rsi14: relativeStrengthIndex(closes, 14), volatility: volatility(closes) };
  }
  const closeSets: Record<string, number[]> = {
    wilder15: WILDER.slice(0, 15), wilder20: WILDER.slice(0, 20), wilder33: WILDER,
    rising: Array.from({ length: 20 }, (_, i) => 100 + i), falling: Array.from({ length: 20 }, (_, i) => 100 - i),
    flat: new Array(20).fill(50), seesaw: [100, 110, 100, 110, 100, 110, 100], calm: [100, 101, 100, 101, 100, 101, 100],
    short3: [10, 11, 12], two: [100, 110], one: [100], zero_close: [1, 0, 2, 3], negative: [1, -1, 2, 3],
  };
  const closeResults = Object.fromEntries(Object.entries(closeSets).map(([name, closes]) => [name, {
    closes, sma3: simpleMovingAverage(closes, 3), sma50: simpleMovingAverage(closes, 50), rsi14: relativeStrengthIndex(closes, 14), volatility: volatility(closes),
  }]));
  const periods = [0, -1, 1.5, 3, 14].map((p) => ({ period: p, sma: simpleMovingAverage([1, 2, 3, 4, 5, 6], p), rsi: relativeStrengthIndex(WILDER, p) }));

  // Built-ins the port has to reproduce for the prompt and the cache key.
  const toFixedInputs = [0.125, 0.375, 0.625, 0.875, 1.005, 2.5, 104.125, 100.125, -0.125, -0.005, 0.005, 99.995, 12345.675, 1e-7, 0, 165.7411, 70.464, 3, 1e15 + 0.5];
  const precisionInputs = [1.25, 12.5, 0.125, 165.7411, 9.96, 99.5, 0.00123456, 1234.5, 15, 25, 35, 0, 1, 100, 0.95, 5e-7];
  const roundInputs = [0.5, 1.5, 2.5, -0.5, -1.5, -2.5, 0.49999999999999994, 3.5, 4.4999999999999, 1e15 + 0.5, 0.2, -0.2];

  // A deterministic sweep of ratios like close / previous close, plus the edges fdlibm branches on.
  const logInputs = [1, 1.0000001, 0.9999999, 2, 0.5, 10, 1.1, 11 / 12, 100 / 101, 1e-300, 5e-324, 1e300, 1.7976931348623157e308, 1 + 2 ** -21, 1 - 2 ** -21, Math.SQRT2, Math.SQRT1_2];
  let seed = 12345;
  for (let i = 0; i < 400; i++) {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    logInputs.push(0.8 + (seed / 2147483648) * 0.4, (seed / 2147483648) * 1000 + 1e-9);
  }
  const evidence = new Map([["A1", "article-1"], ["A2", "article-2"]]);
  const reads: Record<string, string> = {
    ok: JSON.stringify({ read: "Trading 4.4% above its 50-day average while outlets report the licence change.", citations: ["A1", "A2"] }),
    bracketed_lowercase: JSON.stringify({ read: "  Reporting and indicators.  ", citations: [" [a1] ", "A1", "a2]"] }),
    advice: JSON.stringify({ read: "Consider accumulating NWD.", citations: ["A1"] }),
    caused: JSON.stringify({ read: "The licence change caused the price increase.", citations: ["A1"] }),
    led_to: JSON.stringify({ read: "A thing that LED TO a move.", citations: ["A1"] }),
    due_to_word_edge: JSON.stringify({ read: "The introduction produced residual duties.", citations: ["A1"] }),
    unparseable: "I cannot answer that.",
    no_read: JSON.stringify({ citations: ["A1"] }),
    blank_read: JSON.stringify({ read: "   ", citations: ["A1"] }),
    read_not_string: JSON.stringify({ read: 5, citations: ["A1"] }),
    citations_not_array: JSON.stringify({ read: "x", citations: "A1" }),
    citation_not_string: JSON.stringify({ read: "x", citations: ["A1", 2] }),
    empty_citations: JSON.stringify({ read: "x", citations: [] }),
    only_blank_citations: JSON.stringify({ read: "x", citations: ["", "[]"] }),
    unknown_id: JSON.stringify({ read: "x", citations: ["A1", "A99"] }),
    fenced: "```json\n" + JSON.stringify({ read: "Fenced read.", citations: ["A2"] }) + "\n```",
  };
  const validation = Object.fromEntries(Object.entries(reads).map(([name, raw]) => [name, { raw, result: validateMarketRead(raw, evidence) }]));

  const tickerInputs = ["aapl", " AAPL ", "BRK.B", "brk-b", "TOOLONGX", "A1", "1A", "", "BAD TICKER", "a.bcd", "A.B", " nvda ", "ß", "ǆ"];
  const out = {
    node: process.version,
    tickers, quotes, series, indicators, closeResults, periods,
    toFixed: toFixedInputs.map((x) => [x, x.toFixed(2)]),
    toPrecision: precisionInputs.map((x) => [x, Number(x.toPrecision(2))]),
    logs: logInputs.map((x) => [x, Math.log(x)]),
    round: roundInputs.map((x) => [x, Math.round(x)]),
    validation,
    normalizeTicker: tickerInputs.map((raw) => [raw, normalizeTicker(raw)]),
  };
  writeFileSync(resolve(__dirname, "../fixtures/ts_market.json"), JSON.stringify(out, null, 1) + "\n");
  console.log("wrote", Object.keys(out).join(","));
}
main().catch((err) => {
  console.error(err);
  process.exit(1);
});
