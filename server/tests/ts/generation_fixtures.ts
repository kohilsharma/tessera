// Writes server/tests/fixtures/ts_generation.json: inputs and the values the reference TS code returns for them (S01-15).
// Run:
//   cd backend && NODE_ENV=test npx tsx ../server/tests/ts/generation_fixtures.ts
// Nothing here is computed by the Python port; test_generation_port.py only reads the file.
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { analysisRequest, buildAnalysisPrompt, repairRequest } from "../../../backend/src/generation/prompt";
import { isVersionLabel, parsePromptParams } from "../../../backend/src/generation/template";
import { hasProhibitedInvestorLanguage, validateAnalysis } from "../../../backend/src/generation/validate";
import type { SelectedEvidence } from "../../../backend/src/generation/evidence";
import { DEFAULT_PROMPT_PARAMS, type PromptParams } from "../../../backend/src/entities/PromptTemplate";
import { parseModelObject } from "../../../backend/src/lib/modelJson";
import { MockSynthesisProvider } from "../../../backend/src/synthesis/MockSynthesisProvider";

const JS_WS = "\t\n\v\f\r                  　﻿";
const PY_ONLY_WS = "\x1c\x1d\x1e\x1f\x85";
const emoji = "\u{1F600}";

// --- parseModelObject ------------------------------------------------------------------------------------------------
const obj = '{"claims":[{"text":"x","claim_type":"consensus","citations":["A1"]}]}';
const models: Record<string, string> = {
  plain: obj,
  fenced_json: "Here you go:\n```json\n" + obj + "\n```\nbye",
  fenced_bare: "```\n" + obj + "\n```",
  fenced_with_js_whitespace: "```json" + JS_WS + obj + JS_WS + "```",
  fenced_with_python_only_whitespace: "```json" + PY_ONLY_WS + obj + "```",
  prose_prefix: "Sure! " + obj,
  prose_with_braces_before_fence: 'The schema is {claims:[{text}]}.\n```json\n' + obj + "\n```",
  thought_closed: "<thought>I will cite {A1} and [A2] {\"claims\": 1}</thought>" + obj,
  think_closed: "<think>working {x}</think>\n" + obj,
  thought_unclosed: "<thought>ran out of tokens {\"claims\": [" + obj,
  think_unclosed_after_answer: obj + "<think>trailing",
  two_thoughts: "<thought>a</thought><think>b</think>" + obj,
  mismatched_tags: "<thought>a</think>" + obj,
  array_top_level: "[1,2,3]",
  null_literal: "null",
  empty: "",
  not_json: "no braces here",
  truncated: '{"claims":[{"text":"cut',
  nan_literal: '{"claims": NaN}',
  infinity_literal: '{"claims": [Infinity]}',
  neg_infinity_literal: '{"a": -Infinity}',
  duplicate_keys: '{"claims": 1, "claims": [2]}',
  lone_surrogate_escape: '{"claims":[{"text":"a\\ud83db","claim_type":"consensus","citations":["A1"]}]}',
  unicode_text: '{"claims":[{"text":"日本語 café ' + emoji + '","claim_type":"consensus","citations":["A1"]}]}',
  big_number: '{"n": 12345678901234567890, "f": 1.0, "e": 1e400}',
  leading_bom: "﻿" + obj,
  fence_holding_truncated_then_object: "```json\n{\"claims\": [\n```\n" + obj,
  fence_holding_array: "```json\n[1]\n```" + obj,
  newline_inside_string: '{"claims":[{"text":"a\nb"}]}',
  json_with_trailing_text: obj + " thanks {not json}",
};

// --- validateAnalysis ------------------------------------------------------------------------------------------------
const frozen: [string, string][] = [
  ["A1", "P1"],
  ["A2", "P1"],
  ["A3", "P2"],
  ["A4", "P3"],
];
type Lens = "student_context" | "investor_implication";
const claim = (text: string, claim_type: string, citations: unknown) => ({ text, claim_type, citations });
const lensClaim = (lens: Lens, citations = ["A1"], text = "The lens claim over the evidence.") => claim(text, lens, citations);
const consensus = (citations = ["A1", "A2"], text = "Every outlet reports the same target.") => claim(text, "consensus", citations);
const specific = (citations = ["A1"], text = "Only one outlet names the deadline.") => claim(text, "source_specific", citations);
const contradiction = (text: string, supports: unknown, contradicts: unknown) => ({ text, claim_type: "contradiction", sides: { supports, contradicts } });
const answer = (...claims: unknown[]) => JSON.stringify({ claims });
const good = (lens: Lens) => [consensus(), specific(), lensClaim(lens)];

type ValidateInput = {
  lens: Lens;
  raw: string;
  fullPermittedText: boolean;
  surfacedClaimTypes: string[];
};
const ALL = ["consensus", "source_specific", "contradiction"];
const v = (lens: Lens, raw: string, fullPermittedText = true, surfacedClaimTypes: string[] = ALL): ValidateInput => ({
  lens,
  raw,
  fullPermittedText,
  surfacedClaimTypes,
});
const S: Lens = "student_context";
const I: Lens = "investor_implication";

const validates: Record<string, ValidateInput> = {
  all_valid_student: v(S, answer(...good(S))),
  all_valid_investor: v(I, answer(...good(I))),
  fenced_answer: v(S, "```json\n" + answer(...good(S)) + "\n```"),
  thought_then_answer: v(S, "<thought>cite A9</thought>" + answer(...good(S))),
  not_json: v(S, "I cannot do that"),
  array_top_level: v(S, "[]"),
  no_claims_key: v(S, JSON.stringify({ other: [] })),
  empty_claims: v(S, answer()),
  claims_not_array: v(S, JSON.stringify({ claims: "x" })),
  entry_null: v(S, answer(null, ...good(S))),
  entry_number: v(S, answer(7, ...good(S))),
  entry_array: v(S, answer([1], ...good(S))),
  entry_string: v(S, answer("text", ...good(S))),
  text_missing: v(S, answer({ claim_type: "consensus", citations: ["A1"] })),
  text_number: v(S, answer(claim(7 as unknown as string, "consensus", ["A1"]))),
  text_blank: v(S, answer(consensus(["A1"], "   "), ...good(S))),
  text_js_whitespace_only: v(S, answer(consensus(["A1"], JS_WS), ...good(S))),
  text_python_only_whitespace_only_is_text: v(S, answer(consensus(["A1", "A2"], PY_ONLY_WS), specific(), lensClaim(S))),
  text_trimmed_js: v(S, answer(consensus(["A1", "A2"], JS_WS + "Trimmed text" + JS_WS), specific(), lensClaim(S))),
  text_trimmed_keeps_python_only: v(S, answer(consensus(["A1", "A2"], PY_ONLY_WS + "kept" + PY_ONLY_WS), specific(), lensClaim(S))),
  text_bom_edges: v(S, answer(consensus(["A1", "A2"], "﻿bom﻿"), specific(), lensClaim(S))),
  claim_type_missing: v(S, answer({ text: "x", citations: ["A1"] })),
  claim_type_number: v(S, answer({ text: "x", claim_type: 3, citations: ["A1"] })),
  claim_type_other_lens: v(S, answer(...good(S), lensClaim(I))),
  claim_type_null: v(S, answer({ text: "x", claim_type: null, citations: ["A1"] })),
  claim_type_true: v(S, answer({ text: "x", claim_type: true, citations: ["A1"] })),
  claim_type_float: v(S, answer({ text: "x", claim_type: 1.5, citations: ["A1"] })),
  claim_type_big: v(S, answer({ text: "x", claim_type: 1e21, citations: ["A1"] })),
  claim_type_array: v(S, answer({ text: "x", claim_type: ["a", null, 2], citations: ["A1"] })),
  claim_type_object: v(S, answer({ text: "x", claim_type: { a: 1 }, citations: ["A1"] })),
  claim_type_unknown: v(S, answer(claim("x", "opinion", ["A1"]))),
  claim_type_case_sensitive: v(S, answer(claim("x", "Consensus", ["A1"]))),
  citations_missing: v(S, answer({ text: "x", claim_type: "consensus" })),
  citations_string: v(S, answer(claim("x", "consensus", "A1"))),
  citations_non_string_member: v(S, answer(claim("x", "consensus", ["A1", 2]))),
  citations_empty_dropped: v(S, answer(consensus([]), ...good(S))),
  citations_blank_strings_dropped: v(S, answer(consensus(["", "  ", "[]"]), ...good(S))),
  citations_normalised: v(S, answer(consensus([" a1 ", "[a2]", "A1", "[ A2 ]"]), specific(), lensClaim(S))),
  citations_unknown_dropped: v(S, answer(consensus(["A1", "A99"]), ...good(S))),
  citations_all_unknown_dropped: v(S, answer(consensus(["A99"]), consensus(["Z1", "Z1"]), specific(), lensClaim(S))),
  citations_unicode_lookalike: v(S, answer(consensus(["Ａ1"]), ...good(S))),
  citations_kelvin_sign: v(S, answer(consensus(["a1"]), specific(), lensClaim(S))),
  citations_dotless_i_upper: v(S, answer(consensus(["ı1"]), ...good(S))),
  citations_sharp_s: v(S, answer(consensus(["ß1"]), ...good(S))),
  floor_one_claim: v(S, answer(lensClaim(S))),
  floor_no_consensus: v(S, answer(specific(), lensClaim(S))),
  floor_no_lens_claim: v(S, answer(consensus(), specific())),
  floor_two_claims_ok: v(S, answer(consensus(), lensClaim(S))),
  floor_all_citations_bad: v(S, answer(consensus(["A99"]), specific(["B1"]), lensClaim(S, ["C1"]))),
  floor_mixed_reasons: v(S, answer(consensus([]), specific(["A99"]), claim("Investors should buy now.", "consensus", ["A1"]), lensClaim(S))),
  omission_dropped_below_full_text: v(S, answer(consensus(["A1"], "Alpha omitted the deadline."), ...good(S)), false),
  omission_kept_at_full_text: v(S, answer(consensus(["A1"], "Alpha omitted the deadline."), ...good(S)), true),
  omission_refusal_wording: v(S, answer(consensus(["A1"], "Alpha omitted the deadline."), specific(["A1"], "Beta ignores the rest.")), false),
  omission_accent_before_word: v(S, answer(consensus(["A1"], "Alphaéignored the point."), ...good(S)), false),
  omission_accent_after_word: v(S, answer(consensus(["A1"], "Alpha ignoréd the point."), ...good(S)), false),
  omission_unicode_digit_boundary: v(S, answer(consensus(["A1"], "Alpha٣omitted it."), ...good(S)), false),
  omission_each_phrase: v(
    S,
    answer(
      ...[
        "omission", "fails to mention it", "failed to report it", "does not discuss it", "did not cover it", "makes no mention",
        "no coverage of it", "leaves out the date", "silent on it", "says nothing about it", "absent from the piece", "missing from the piece",
        "overlooked the date", "neglected to say", "neglects to say", "omits", "omitting", "FAILS TO NOTE",
      ].map((text, i) => consensus(["A1"], `Report ${i}: ${text}`)),
      ...good(S),
    ),
    false,
  ),
  omission_near_misses: v(
    S,
    answer(
      ...["The company omitt", "Foreign minister", "ignite the market", "ignoring is bliss", "it is not mentioned", "noting the mention of it", "fail to mention"].map(
        (text) => consensus(["A1"], text),
      ),
      ...good(S),
    ),
    false,
  ),
  advice_each_phrase: v(
    I,
    answer(
      ...[
        "Investors should buy the stock.",
        "You must sell before the print.",
        "We ought to hold through earnings.",
        "Readers should not add exposure.",
        "Analysts recommend investors buy shares.",
        "Advising holders to exit.",
        "They urge shareholders to divest.",
        "Consider accumulating the shares.",
        "Considering selling the stake.",
        "Sell the position ahead of the decision.",
        "Hold until Friday.",
        "Our price target is set.",
        "Fair share target noted.",
        "Profit target hit.",
        "The target price is raised.",
        "PT $120 from the desk.",
        "PT\t$120",
        "Fair value at $40 per share.",
        "Fair value of $40 per share.",
        "A 25% upside is expected.",
        "A 25 % downside risk.",
        "A good entry point arrives.",
        "A strong buy rating.",
        "A strong sell.",
      ].map((text) => consensus(["A1"], text)),
      ...good(I),
    ),
  ),
  advice_near_misses: v(
    I,
    answer(
      ...[
        "The company will buy the plant.",
        "The board recommended shareholders hold.",
        "Shares rose 25% on the news.",
        "The firm sold its stake in March.",
        "Investors bought the dip.",
        "He said you should see the plant.",
        "Buy-side analysts held a call.",
        "Holders of the bond were paid.",
        "A fair value measurement rule.",
      ].map((text) => consensus(["A1"], text)),
      ...good(I),
    ),
  ),
  advice_across_newline: v(I, answer(consensus(["A1"], "Investors\nshould\nbuy now"), ...good(I))),
  advice_dot_breaks_gap: v(I, answer(consensus(["A1"], "Investors. should buy"), ...good(I))),
  advice_gap_41_chars: v(I, answer(consensus(["A1"], "Investors " + "x".repeat(41) + " should buy"), ...good(I))),
  advice_gap_40_chars: v(I, answer(consensus(["A1"], "Investors " + "x".repeat(30) + " should buy"), ...good(I))),
  advice_pt_with_unicode_space: v(I, answer(consensus(["A1"], "PT $5 target"), ...good(I))),
  advice_pt_with_python_only_space: v(I, answer(consensus(["A1"], "PT\x1c$5"), ...good(I))),
  advice_bare_imperative_after_newline: v(I, answer(consensus(["A1"], "Fine.\nSell it"), ...good(I))),
  advice_accented_boundary: v(I, answer(consensus(["A1"], "Sellé the position"), ...good(I))),
  advice_case_insensitive_dotless: v(I, answer(consensus(["A1"], "ınvestors should buy"), ...good(I))),
  advice_kelvin_in_word: v(I, answer(consensus(["A1"], "Investors should Keep holding"), ...good(I))),
  contradiction_valid: v(S, answer(contradiction("Alpha says up; Gamma says down.", ["A1"], ["A3"]), ...good(S))),
  contradiction_same_publisher: v(S, answer(contradiction("Same house on both sides.", ["A1"], ["A2"]), ...good(S))),
  contradiction_overlapping_ids: v(S, answer(contradiction("Same id on both sides.", ["A1", "A3"], ["A3"]), ...good(S))),
  contradiction_one_overlapping_publisher: v(S, answer(contradiction("Publisher P1 on both.", ["A1", "A3"], ["A2"]), ...good(S))),
  contradiction_empty_side: v(S, answer(contradiction("No opposition.", ["A1"], []), ...good(S))),
  contradiction_blank_side_ids: v(S, answer(contradiction("Blank ids.", ["A1"], ["", "[ ]"]), ...good(S))),
  contradiction_sides_missing: v(S, answer({ text: "No sides", claim_type: "contradiction", citations: ["A1", "A3"] }, ...good(S))),
  contradiction_sides_array: v(S, answer({ text: "Array sides", claim_type: "contradiction", sides: [["A1"], ["A3"]] }, ...good(S))),
  contradiction_sides_null: v(S, answer({ text: "Null sides", claim_type: "contradiction", sides: null }, ...good(S))),
  contradiction_side_not_array: v(S, answer({ text: "String side", claim_type: "contradiction", sides: { supports: "A1", contradicts: ["A3"] } }, ...good(S))),
  contradiction_side_non_string: v(S, answer({ text: "Number id", claim_type: "contradiction", sides: { supports: [1], contradicts: ["A3"] } }, ...good(S))),
  contradiction_unknown_id: v(S, answer(contradiction("Unknown side id.", ["A1"], ["A99"]), ...good(S))),
  contradiction_normalised_and_deduped: v(S, answer(contradiction("Normalised sides.", [" a1 ", "[A1]"], ["a3", "A3"]), ...good(S))),
  contradiction_omission_text_bad_sides_below_full: v(S, answer({ text: "Alpha omitted it", claim_type: "contradiction", sides: { supports: "A1" } }, ...good(S)), false),
  contradiction_omission_text_bad_sides_full: v(S, answer({ text: "Alpha omitted it", claim_type: "contradiction", sides: { supports: "A1" } }, ...good(S)), true),
  contradiction_omission_text_valid_sides_below_full: v(S, answer(contradiction("Alpha omitted it", ["A1"], ["A3"]), ...good(S)), false),
  contradiction_advice_text: v(I, answer(contradiction("Investors should buy now", ["A1"], ["A3"]), ...good(I))),
  contradiction_not_surfaced: v(S, answer(contradiction("Alpha says up; Gamma says down.", ["A1"], ["A3"]), ...good(S)), true, ["consensus", "source_specific"]),
  source_specific_not_surfaced: v(S, answer(...good(S)), true, ["consensus"]),
  consensus_not_surfaced_is_still_required: v(S, answer(...good(S)), true, ["source_specific"]),
  lens_claim_not_in_surfaced_list_still_kept: v(S, answer(...good(S)), true, ["consensus"]),
  lens_claim_other_lens_is_structural: v(I, answer(...good(I), lensClaim(S))),
  unknown_ids_deduped_in_result: v(S, answer(consensus(["A99", "A98"]), specific(["A99"]), consensus(["A1"]), lensClaim(S))),
  counts_over_many: v(S, answer(...good(S), ...Array.from({ length: 9 }, (_, i) => consensus(["A1", `Z${i}`])))),
  extra_fields_ignored: v(S, answer({ ...consensus(), confidence: 0.9, extra: { a: 1 } }, specific(), lensClaim(S))),
  text_with_brackets_kept: v(S, answer(consensus(["A1", "A2"], "Says [A1] and (A2) match"), specific(), lensClaim(S))),
  structural_after_dropped_claim: v(S, answer(consensus(["A99"]), { text: "x", claim_type: "opinion", citations: ["A1"] })),
  structural_citations_not_list_in_second: v(S, answer(consensus(), { text: "x", claim_type: "consensus", citations: 5 })),
  structural_index_reported: v(S, answer(consensus(), consensus(), { claim_type: "consensus", citations: ["A1"] })),
};

const validation = Object.fromEntries(
  Object.entries(validates).map(([name, input]) => {
    const result = validateAnalysis(input.raw, input.lens, new Map(frozen), {
      fullPermittedText: input.fullPermittedText,
      surfacedClaimTypes: input.surfacedClaimTypes as ("consensus" | "source_specific" | "contradiction")[],
    });
    return [name, { input, frozen, expected: result }];
  }),
);

// --- hasProhibitedInvestorLanguage: every phrase against edge text ---------------------------------------------------
const adviceTexts = [
  "", "Investors should buy", "investors should buy", "investors should sell", "you\u0085must sell", "We must hold it", "PT $5", "PT $5",
  "PT﻿$5", "PT\x1c$5", "price target", "price\x1ctarget", "target price", "entry point", "strong buy", "strong\x85sell", "25% upside",
  "25%\x1cupside", "advis", "advising to buy", "urgently sell", "recommends to exit", "consider\nbuying", "buy", "Buy", "BUY now", " buy", "x buy",
  "short squeeze", "shorts", "hold", "holds", "exit poll", "holder", "holders should sell short", "readers﻿should buy", "readers\x1cshould buy",
  "İnvestors should buy", "ınvestors should buy", "INVESTORS SHOULD BUY", "tRaDeRs sHoUlD sElL", "a".repeat(5000) + " investors should buy", "investors " + "a".repeat(5000) + " should buy",
];
const advice = adviceTexts.map((text) => ({ text, prohibited: hasProhibitedInvestorLanguage(text) }));

// --- parsePromptParams / isVersionLabel ------------------------------------------------------------------------------
const p = (over: Record<string, unknown> = {}, drop: string[] = []) => {
  const base: Record<string, unknown> = {
    tone: "calm and plain",
    lensEmphasis: "weigh the timeline",
    claimCount: { min: 3, max: 6 },
    surfacedClaimTypes: ["consensus", "contradiction"],
  };
  for (const key of drop) delete base[key];
  return JSON.stringify({ ...base, ...over });
};
const longAstral = emoji.repeat(120);
const params: Record<string, string> = {
  valid: p(),
  valid_defaults_shape: JSON.stringify(DEFAULT_PROMPT_PARAMS),
  not_an_object_null: "null",
  not_an_object_array: "[]",
  not_an_object_string: '"x"',
  not_an_object_number: "7",
  not_an_object_true: "true",
  tone_missing: p({}, ["tone"]),
  lens_missing: p({}, ["lensEmphasis"]),
  tone_number: p({ tone: 5 }),
  tone_null: p({ tone: null }),
  tone_empty_ok: p({ tone: "", lensEmphasis: "" }),
  tone_240_ok: p({ tone: "a".repeat(240) }),
  tone_241: p({ tone: "a".repeat(241) }),
  lens_241: p({ lensEmphasis: "a".repeat(241) }),
  tone_120_astral_is_240_units: p({ tone: longAstral }),
  tone_121_astral_is_242_units: p({ tone: emoji.repeat(121) }),
  tone_whitespace_collapsed: p({ tone: `  calm\n\nand\t\tplain${JS_WS}ok  ` }),
  tone_python_only_whitespace_kept: p({ tone: `a${PY_ONLY_WS}b` }),
  tone_brackets_neutralised: p({ tone: "say [A1] and ]x[", lensEmphasis: "[A9]" }),
  tone_only_js_whitespace: p({ tone: JS_WS }),
  tone_bom_edges: p({ tone: "﻿ok﻿" }),
  tone_lone_surrogate: p({ tone: "a\ud83db" }),
  claimcount_missing: p({}, ["claimCount"]),
  claimcount_array: p({ claimCount: [3, 6] }),
  claimcount_null: p({ claimCount: null }),
  claimcount_string_numbers: p({ claimCount: { min: "3", max: "6" } }),
  claimcount_bool_min: p({ claimCount: { min: true, max: 6 } }),
  claimcount_bool_max: p({ claimCount: { min: 3, max: true } }),
  claimcount_float_integral: JSON.stringify({ tone: "", lensEmphasis: "", claimCount: { min: 2.0, max: 6.0 }, surfacedClaimTypes: ["consensus"] }),
  claimcount_float_fraction: p({ claimCount: { min: 2.5, max: 6 } }),
  claimcount_exponent_integral: JSON.stringify({ tone: "", lensEmphasis: "", claimCount: { min: 2, max: 8 }, surfacedClaimTypes: ["consensus"] }).replace('"max":8', '"max":8e0'),
  claimcount_huge_integral: p({ claimCount: { min: 3, max: 1e21 } }),
  claimcount_infinity_literal: p().replace('"max":6', '"max":1e999'),
  claimcount_min_1: p({ claimCount: { min: 1, max: 6 } }),
  claimcount_min_2_ok: p({ claimCount: { min: 2, max: 6 } }),
  claimcount_min_negative: p({ claimCount: { min: -5, max: 6 } }),
  claimcount_max_8_ok: p({ claimCount: { min: 3, max: 8 } }),
  claimcount_max_9: p({ claimCount: { min: 3, max: 9 } }),
  claimcount_min_above_max: p({ claimCount: { min: 5, max: 4 } }),
  claimcount_min_equals_max: p({ claimCount: { min: 4, max: 4 } }),
  claimcount_min_below_and_above_order: p({ claimCount: { min: 1, max: 9 } }),
  claimcount_negative_zero: p().replace('"min":3', '"min":-0'),
  claimcount_missing_min: p({ claimCount: { max: 6 } }),
  surfaced_missing: p({}, ["surfacedClaimTypes"]),
  surfaced_not_array: p({ surfacedClaimTypes: "consensus" }),
  surfaced_unknown_type: p({ surfacedClaimTypes: ["consensus", "opinion"] }),
  surfaced_lens_type: p({ surfacedClaimTypes: ["consensus", "student_context"] }),
  surfaced_without_consensus: p({ surfacedClaimTypes: ["source_specific", "contradiction"] }),
  surfaced_empty: p({ surfacedClaimTypes: [] }),
  surfaced_reordered_and_duplicated: p({ surfacedClaimTypes: ["contradiction", "consensus", "contradiction", "source_specific"] }),
  surfaced_non_string_member: p({ surfacedClaimTypes: ["consensus", 1] }),
  surfaced_case_sensitive: p({ surfacedClaimTypes: ["Consensus"] }),
  extra_keys_dropped: p({ strict: false, floor: 0, phrases: ["x"] }),
  order_tone_before_claimcount: p({ tone: 5, claimCount: null }),
  order_claimcount_before_surfaced: p({ claimCount: { min: 1, max: 6 }, surfacedClaimTypes: [] }),
  order_min_floor_before_max_ceiling: p({ claimCount: { min: 1, max: 99 } }),
  order_ceiling_before_min_above_max: p({ claimCount: { min: 9, max: 9 } }),
};
const parsedParams = Object.fromEntries(
  Object.entries(params).map(([name, json]) => {
    const text = json;
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = "UNPARSEABLE";
    }
    return [name, { json: text, result: parsed === "UNPARSEABLE" ? null : parsePromptParams(parsed) }];
  }),
);

const versions = [
  "2026-09-03", "v1", "a", "A.b_c-d", "0", ".x", "-x", "_x", "x".repeat(64), "x".repeat(65), "", " v1", "v1 ", "v1\n", "v 1", "v/1", "日本", "é", "v1 ",
  "v1\u0085", "﻿v1", "v.1.2", "V1", "1".repeat(64), "a-".repeat(32), "a-".repeat(33),
];
const versionLabels = versions.map((version) => ({ version, valid: isVersionLabel(version) }));
const nonStringVersions = [null, 5, true, [], {}].map((value) => ({ json: JSON.stringify(value), valid: isVersionLabel(value) }));

// --- prompts ---------------------------------------------------------------------------------------------------------
const row = (i: number, over: Partial<SelectedEvidence> = {}): SelectedEvidence => ({
  evidenceId: `A${i}`,
  articleId: `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`,
  articleContentHash: `hash${i}`,
  title: `Title ${i}`,
  url: `https://example.com/story/${i}`,
  publishedAt: new Date(Date.UTC(2026, 10, 5, 10, 0, i, 100 + i)),
  analysisTextMode: "licensed_full_text",
  publisherId: `11111111-1111-4111-8111-${String(i % 3).padStart(12, "0")}`,
  publisherName: `Publisher ${i % 3}`,
  publisherDomain: `p${i % 3}.example`,
  termsClass: "licensed",
  sourceRank: i,
  selectionReason: "centroid_rank",
  excerpt: `Excerpt ${i}`,
  analysisText: `body ${i}`,
  ...over,
});
const evidenceSets: Record<string, SelectedEvidence[]> = {
  three: [row(1), row(2), row(3)],
  two_same_publisher: [row(1, { publisherName: "Same Wire" }), row(2, { publisherName: "Same Wire" })],
  brackety: [
    row(1, { title: "Brackets [A9] here", publisherName: "Pub [X] ]Y[", excerpt: "an (already) clean excerpt" }),
    row(2, { title: "Café ☕ 日本語", publisherName: "Zürich Post", publishedAt: new Date("2026-01-01T00:00:00.000Z") }),
  ],
  single: [row(1)],
  midnight: [row(1, { publishedAt: new Date("2026-12-31T23:59:59.999Z") }), row(2, { publishedAt: new Date("2026-01-01T00:00:00.000Z") })],
  four_modes: [row(1), row(2, { publisherName: "Other" })],
};
const paramSets: Record<string, PromptParams> = {
  default: DEFAULT_PROMPT_PARAMS,
  tuned: { tone: "calm and plain", lensEmphasis: "weigh the timeline", claimCount: { min: 2, max: 4 }, surfacedClaimTypes: ["consensus", "contradiction"] },
  consensus_only: { tone: "", lensEmphasis: "", claimCount: { min: 2, max: 2 }, surfacedClaimTypes: ["consensus"] },
  no_contradiction: { tone: "dry", lensEmphasis: "", claimCount: { min: 3, max: 8 }, surfacedClaimTypes: ["consensus", "source_specific"] },
  emphasis_only: { tone: "", lensEmphasis: "look at margins", claimCount: { min: 3, max: 6 }, surfacedClaimTypes: ["consensus", "source_specific", "contradiction"] },
};
const modes = ["licensed_full_text", "manual_fixture", "api_content", "feed_excerpt", "metadata_only"] as const;
const prompts: { set: string; lens: Lens; mode: string; params: string; request: unknown; repair: unknown }[] = [];
for (const [setName, rows] of Object.entries(evidenceSets)) {
  for (const lens of [S, I]) {
    for (const mode of setName === "three" ? modes : (["licensed_full_text", "feed_excerpt"] as const)) {
      for (const [paramName, paramSet] of Object.entries(paramSets)) {
        if (setName !== "three" && paramName !== "default" && paramName !== "tuned") continue;
        prompts.push({
          set: setName,
          lens,
          mode,
          params: paramName,
          request: analysisRequest(rows, lens, mode, paramSet),
          repair: repairRequest(rows, lens, mode, paramSet, 'It said [A1] and "x"\n' + "y".repeat(1100) + "[A2]", "claim 1 cited no evidence id; no consensus claim survived"),
        });
      }
    }
  }
}
const repairAnswers = ["short", "[A1] [A2]", "a".repeat(1000) + "]", "é".repeat(1100), emoji.repeat(600), "line1\nline2 {x}"];
const repairs = repairAnswers.map((rejected) => ({
  rejected,
  request: repairRequest(evidenceSets.three, S, "licensed_full_text", DEFAULT_PROMPT_PARAMS, rejected, "claim 1 cited no evidence id"),
}));
void buildAnalysisPrompt;

// --- Mock ------------------------------------------------------------------------------------------------------------
const mock = new MockSynthesisProvider();
const mockRequests: Record<string, unknown> = {
  story_name: { task: "story_name", prompt: "Headlines:\n- First headline here\n- Second one", json: true },
  story_name_crlf: { task: "story_name", prompt: "Headlines:\r\n- First CRLF headline\r\n- Second", json: true },
  story_name_no_match: { task: "story_name", prompt: "nothing listed", json: true },
  story_name_long: { task: "story_name", prompt: "- " + "x".repeat(300), json: true },
  story_name_cut_pair: { task: "story_name", prompt: "- " + "y".repeat(107) + emoji + "tail", json: true },
  story_name_line_separator: { task: "story_name", prompt: "pre - after separator - later", json: true },
  story_name_first_line_dash: { task: "story_name", prompt: "- at very start\n- second", json: true },
  story_name_midline_dash: { task: "story_name", prompt: "a - not a bullet\n-no space\n- real", json: true },
  flashcard_questions: { task: "flashcard_questions", prompt: "Claims:\n1. First\n2. Second\n10. Tenth\nx 3. no", json: true },
  flashcard_questions_unicode_digits: { task: "flashcard_questions", prompt: "٣. arabic\n4. ok", json: true },
  flashcard_questions_cr: { task: "flashcard_questions", prompt: "1. a\r2. b 3. c", json: true },
  flashcard_questions_none: { task: "flashcard_questions", prompt: "no list", json: true },
  flashcard_cards: { task: "flashcard_cards", prompt: "[A1] one [A2] two [A10] ten [a3] lower [B1]", json: true },
  market_read: { task: "market_read", prompt: "[A1] [A2] [A1] [A3]", json: true },
  market_read_none: { task: "market_read", prompt: "no ids", json: true },
  not_json: { task: "synthesis", prompt: "Plain prompt " + "z".repeat(200), json: false },
  not_json_cut_pair: { task: "synthesis", prompt: "q".repeat(119) + emoji + "tail", json: false },
  not_json_default_task: { prompt: "No task given", json: false },
  synthesis_two_ids: { task: "synthesis", prompt: "[A1] x\n[A2] y\n[A3] z\nstudent_context please", json: true },
  synthesis_one_id_lens: { task: "synthesis", prompt: "[A1] x\ninvestor_implication please", json: true },
  synthesis_no_ids: { task: "synthesis", prompt: "nothing cited student_context", json: true },
  synthesis_no_lens: { task: "synthesis", prompt: "[A1] [A2]", json: true },
  synthesis_default_task: { prompt: "[A1] [A2] student_context", json: true },
  synthesis_ids_uppercase_lowercase: { task: "synthesis", prompt: "[a1] [B-2] [Ab-c-9] [" + "x".repeat(64) + "] [" + "x".repeat(65) + "] [A_1] [A 1] [] [Ａ1] [KK]", json: true },
  synthesis_lens_boundary: { task: "synthesis", prompt: "[A1] [A2] xstudent_context student_contexty investor_implication_ student_context", json: true },
  synthesis_lens_boundary_accent: { task: "synthesis", prompt: "[A1] [A2] éstudent_context", json: true },
  synthesis_both_lenses: { task: "synthesis", prompt: "[A1] [A2] investor_implication then student_context", json: true },
  synthesis_nested_brackets: { task: "synthesis", prompt: "[[A1]] [A2]] [[A3]", json: true },
};
async function main() {
const mockOut = Object.fromEntries(
  await Promise.all(Object.entries(mockRequests).map(async ([name, req]) => [name, { request: req, answer: await mock.complete(req as never) }])),
);
// Every prompt above, answered by the Mock: the end-to-end shape the no-key path depends on.
const mockOnPrompts = await Promise.all(
  prompts.slice(0, 40).map(async (entry) => ({ set: entry.set, lens: entry.lens, mode: entry.mode, params: entry.params, answer: await mock.complete(entry.request as never) })),
);

const originInputs = [
  "https://api.deepseek.com", "https://API.DeepSeek.com:443/v1/", "https://api.deepseek.com:8443", "http://x.example:80", "http://x.example:8080",
  "https://[::1]:443/", "https://[::1]:8443/", "https://user:pw@host.example/", "https://bücher.example/", "HTTPS://Host.Example", "https://host.example./",
  "https://host.example:00443", "https://1.2.3.4:443", "not a url", "", "https:///x", "ftp://f.example:21/", "https://host.example\\path", " https://pad.example ",
  "https://host.example:99999", "https://host.example:0", "https://a.example/with space", "https://a_b.example/", "https://%41.example/",
];
const origins = originInputs.map((input) => {
  try {
    return { input, origin: new URL(input).origin };
  } catch {
    return { input, origin: "ERR" };
  }
});

const out = {
  produced_by: "cd backend && NODE_ENV=test npx tsx ../server/tests/ts/generation_fixtures.ts",
  node: process.version,
  models: Object.fromEntries(Object.entries(models).map(([name, raw]) => [name, { raw, parsed: parseModelObject(raw) }])),
  frozen,
  validation,
  advice,
  params: parsedParams,
  versionLabels,
  origins,
  nonStringVersions,
  evidenceSets: Object.fromEntries(
    Object.entries(evidenceSets).map(([name, rows]) => [name, rows.map(({ analysisText: _a, ...r }) => ({ ...r, publishedAt: r.publishedAt.toISOString() }))]),
  ),
  paramSets,
  prompts,
  repairs,
  mock: mockOut,
  mockOnPrompts,
};
writeFileSync(resolve(__dirname, "../fixtures/ts_generation.json"), JSON.stringify(out, null, 1) + "\n");
console.log("wrote", Object.keys(out).join(","), "validation cases:", Object.keys(validation).length, "prompts:", prompts.length);
}
main().catch((err) => {
  console.error(err);
  process.exit(1);
});
