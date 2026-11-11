// Writes server/tests/fixtures/ts_evidence_hashes.json: inputs and the values the reference TS code returns for them.
// Run (S01-14 recorded this command):
//   cd backend && NODE_ENV=test npx tsx ../server/tests/ts/evidence_fixtures.ts
// Nothing here is computed by the Python port; test_evidence.py only reads the file.
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  contentHashOf,
  evidenceContentHash,
  evidenceDataMode,
  excerptOf,
  withoutCitationBrackets,
  type SelectedEvidence,
} from "../../../backend/src/generation/evidence";

// Every code point JS's /\s/ matches, and the ones Python's str.split()/\s add (\x1c-\x1f, \x85).
const JS_WS = "\t\n\v\f\r                  　﻿";
const PY_ONLY_WS = "\x1c\x1d\x1e\x1f\x85";
const emoji = "\u{1F600}";
const words = (n: number) => Array.from({ length: n }, (_, i) => `w${i}`).join(" ");

const texts: Record<string, string> = {
  plain: "A plain sentence about quantum computing.",
  empty: "",
  js_whitespace_everywhere: `${JS_WS}alpha${JS_WS}beta${JS_WS}${JS_WS}gamma${JS_WS}`,
  python_only_whitespace_kept: `alpha${PY_ONLY_WS}beta \x1c gamma`,
  bom_edges: "﻿﻿body﻿",
  brackets: "[sic] said [A2] and ][ (x) [Video]",
  words_over_limit: words(600),
  one_long_token: "x".repeat(1700),
  space_too_early_to_cut_at: `${"y".repeat(1000)} ${"z".repeat(900)}`,
  space_just_inside_window: `${"a".repeat(1301)} ${"b".repeat(400)}`,
  space_just_outside_window: `${"a".repeat(1300)} ${"b".repeat(400)}`,
  exactly_1500_units: "a".repeat(1500),
  exactly_1501_units: "a".repeat(1501),
  trailing_space_at_cut: `${"a".repeat(1499)} ${"b".repeat(10)}`,
  emoji_pair_split_by_cut: `${"a".repeat(1499)}${emoji}${"b".repeat(50)}`,
  emoji_pair_ends_at_cut: `${"a".repeat(1498)}${emoji}${"b".repeat(50)}`,
  emoji_800_is_1600_units: emoji.repeat(800),
  emoji_750_is_1500_units: emoji.repeat(750),
  emoji_with_spaces: `${emoji} `.repeat(600),
  cjk_and_accents: `${"日本語のニュース記事 café naïve ".repeat(80)}`,
  whitespace_collapse_shortens_below_limit: `${"a ".repeat(100)}${" ".repeat(2000)}end`,
};

const ctrl = Array.from({ length: 0x20 }, (_, i) => String.fromCharCode(i)).join("") + "\u007f\u0080\u009f  \"\\/";
const hashTexts: Record<string, string> = {
  ...texts,
  lone_high_surrogate: "a\ud83db",
  lone_low_surrogate: "a\ude00b",
  control_chars: ctrl,
  astral: `${emoji}${emoji}`,
};

const base = (i: number, over: Partial<SelectedEvidence> = {}): SelectedEvidence => ({
  evidenceId: `A${i}`,
  articleId: `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`,
  articleContentHash: contentHashOf(`body ${i}`),
  title: `Title ${i}`,
  url: `https://example.com/story/${i}`,
  publishedAt: new Date(Date.UTC(2026, 10, 5, 10, 0, i, 100 + i)),
  analysisTextMode: "licensed_full_text",
  publisherId: `11111111-1111-4111-8111-${String(i % 3).padStart(12, "0")}`,
  publisherName: `Publisher ${i % 3}`,
  publisherDomain: `p${i % 3}.example`,
  termsClass: "licensed",
  sourceRank: i,
  selectionReason: i === 1 ? "earliest_reporting" : "centroid_rank",
  excerpt: `Excerpt ${i}`,
  analysisText: `body ${i}`,
  ...over,
});

const sets: Record<string, SelectedEvidence[]> = {
  empty: [],
  single: [base(1)],
  three: [base(1), base(2), base(3)],
  twelve_ranks_skip: Array.from({ length: 12 }, (_, i) => base(i + 1, { sourceRank: (i + 1) * 3 + (i > 5 ? 1 : 0) })),
  ms_edges: [
    base(1, { publishedAt: new Date("2026-01-01T00:00:00.000Z") }),
    base(2, { publishedAt: new Date("2026-01-01T00:00:00.007Z") }),
    base(3, { publishedAt: new Date("2026-12-31T23:59:59.999Z") }),
  ],
  control_and_unicode: [
    base(1, { title: ctrl, publisherName: `Café ${emoji} 日本`, excerpt: `line1\nline2\ttab sep "q" \\ /` }),
    base(2, { publisherDomain: "bücher.example", url: "https://example.com/a?b=1&c=é#frag" }),
  ],
  lone_surrogates: [
    base(1, { title: "T\ud83d", excerpt: excerptOf(texts.emoji_pair_split_by_cut) }),
    base(2, { publisherName: "\ude00N" }),
  ],
  all_reasons: [
    base(1, { selectionReason: "earliest_reporting" }),
    base(2, { selectionReason: "latest_reporting" }),
    base(3, { selectionReason: "centroid_rank" }),
  ],
};

const modeLists: string[][] = [
  ["licensed_full_text"], ["manual_fixture"], ["manual_fixture", "licensed_full_text"], ["licensed_full_text", "manual_fixture"],
  ["api_content", "feed_excerpt", "metadata_only"], ["feed_excerpt", "api_content"], ["manual_fixture", "api_content"],
  ["metadata_only", "metadata_only"], [],
];

const out = {
  produced_by: "cd backend && NODE_ENV=test npx tsx ../server/tests/ts/evidence_fixtures.ts",
  node: process.version,
  contentHash: Object.fromEntries(Object.entries(hashTexts).map(([k, v]) => [k, { text: v, hash: contentHashOf(v) }])),
  excerpt: Object.fromEntries(Object.entries(texts).map(([k, v]) => [k, { text: v, excerpt: excerptOf(v) }])),
  brackets: Object.fromEntries(Object.entries(texts).map(([k, v]) => [k, { text: v, out: withoutCitationBrackets(v) }])),
  evidenceHash: Object.fromEntries(
    Object.entries(sets).map(([k, rows]) => [
      k,
      { rows: rows.map(({ analysisText: _a, termsClass: _t, ...row }) => ({ ...row, publishedAt: row.publishedAt.toISOString() })), hash: evidenceContentHash(rows) },
    ]),
  ),
  dataMode: modeLists.map((modes) => ({ modes, mode: evidenceDataMode(modes.map((m) => ({ analysisTextMode: m }) as SelectedEvidence)) })),
  whitespace: {
    js_class: Array.from({ length: 0x110000 }, (_, c) => c).filter((c) => /\s/.test(String.fromCodePoint(c))),
    trim: Array.from({ length: 0x110000 }, (_, c) => c).filter((c) => String.fromCodePoint(c).trim() === ""),
  },
};
writeFileSync(resolve(__dirname, "../fixtures/ts_evidence_hashes.json"), JSON.stringify(out, null, 1) + "\n");
console.log("wrote", Object.keys(out).join(","));
