// Writes server/tests/fixtures/ts_gdelt.json: inputs and the values the reference TS code returns for them (GKG, DOC).
// Run (S01-20 recorded this command):
//   cd backend && TZ=UTC NODE_ENV=test npx tsx ../server/tests/ts/gdelt_fixtures.ts
// Nothing here is computed by the Python port; tests/test_ingestion_gdelt.py only reads the file. No network, no Docker.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { strToU8, zipSync } from "../../../backend/node_modules/fflate";
import { docRequestUrl, parseDocArtList } from "../../../backend/src/ingestion/doc";
import {
  gkgWindowUrl,
  isGkgWindowStamp,
  parseGdeltStamp,
  parseGkgCsv,
  planGkgCatchUp,
  readGkgArchive,
  resolveGkgWindowUrl,
} from "../../../backend/src/ingestion/gkg";

const fixtures = resolve(__dirname, "../fixtures/ingestion");
const iso = (date: Date | null) => (date === null ? null : date.toISOString());
const message = (err: unknown) => (err instanceof Error ? err.message : String(err));
function attempt<T>(fn: () => T): { value: T } | { error: string } {
  try {
    return { value: fn() };
  } catch (err) {
    return { error: message(err) };
  }
}

// --- GKG rows --------------------------------------------------------------------------------------------------------

// A 27-field row with only the fields under test filled in. Field numbers are gkg.ts's.
function row(set: Record<number, string>): string {
  const fields = Array.from({ length: 27 }, () => "");
  for (const [index, value] of Object.entries(set)) fields[Number(index)] = value;
  return fields.join("\t");
}
const location = (name: string, lat: string, lon: string, offset = "10", feature = "123", country = "US") =>
  ["4", name, country, "US01", "", lat, lon, feature, offset].join("#");

const csvInline: Record<string, string> = {
  tone_prefix: row({ 0: "r1", 1: "20260830190000", 3: "Example.COM", 4: "https://example.com/a", 15: "1.5abc,2,3", 26: "<PAGE_TITLE>T &amp; U</PAGE_TITLE>" }),
  tone_forms: [
    row({ 0: "t1", 1: "20260830190000", 15: " -2.5e1,0" }),
    row({ 0: "t2", 1: "20260830190000", 15: ".5," }),
    row({ 0: "t3", 1: "20260830190000", 15: "1.e2" }),
    row({ 0: "t4", 1: "20260830190000", 15: "1e" }),
    row({ 0: "t5", 1: "20260830190000", 15: "Infinity,1" }),
    row({ 0: "t6", 1: "20260830190000", 15: "0x10,1" }),
    row({ 0: "t7", 1: "20260830190000", 15: "1e999,1" }),
    row({ 0: "t8", 1: "20260830190000", 15: "-,1" }),
    row({ 0: "t9", 1: "20260830190000", 15: "  7.25" }),
    row({ 0: "t10", 1: "20260830190000", 15: "١٢" }),
  ].join("\n"),
  stamps: [
    row({ 0: "s1", 1: "00500101000000" }),
    row({ 0: "s2", 1: "20260230000000" }),
    row({ 0: "s3", 1: "20260830240000" }),
    row({ 0: "s4", 1: "20260830235960" }),
    row({ 0: "s5", 1: "20240229120000" }),
    row({ 0: "s6", 1: "21000229120000" }),
    row({ 0: "s7", 1: "0100010100000" }),
    row({ 0: "s8", 1: "20260830190000", 26: "<PAGE_PRECISEPUBTIMESTAMP>20260830180000</PAGE_PRECISEPUBTIMESTAMP>" }),
    row({ 0: "s9", 1: "20260830190000", 26: "<PAGE_PRECISEPUBTIMESTAMP>20261330180000</PAGE_PRECISEPUBTIMESTAMP>" }),
    row({ 0: "s10", 1: "٢٠٢٦٠٨٣٠١٩٠٠٠٠" }),
  ].join("\n"),
  offsets: row({
    0: "o1",
    1: "20260830190000",
    12: "Mark Carney,12;Mia, Jr.,40;Nobody,;Nobody2,abc;,7;  ,8;Big,1234567890;Edge,999999999;NoComma;Padded , 15 ;Trail,3\r",
    14: "UN,5;U.N.,5;UN,5",
    8: "TAX,1;WB_698_TRADE,22;",
  }),
  locations: row({
    0: "l1",
    1: "20260830190000",
    10: [
      location("Chennai, Tamil Nadu, India", "13.0833", "80.2833", "10", "-1235", "IN"),
      location("Whole", "", "", "20", "US", "US"),
      location("Dot", "12.", "-0", "30"),
      location("Plus", "+5", ".5", "31"),
      location("Exp", "1e5", "2", "32"),
      location("Edge", "90", "180", "33"),
      location("OverLat", "90.0001", "10", "34"),
      location("OverLon", "10", "-180.5", "35"),
      location("Garbage", "north", "10", "36"),
      location("NoOffset", "1", "2", ""),
      location("Tiny", "0.0000001", "123456789012345678901234", "37"),
      location("  ", "1", "2", "38"),
      location("Sp", " 7 ", " 8", "39"),
      "4#only#three#parts",
    ].join(";"),
  }),
  field_counts: [row({ 0: "ok1", 1: "20260830190000", 3: "a.com", 4: "https://a.com/x", 26: "<PAGE_TITLE>Ok</PAGE_TITLE>" }), "short\trow", row({ 0: "ok2" }) + "\textra"].join("\n"),
  line_endings: [
    row({ 0: "e1", 1: "20260830190000", 3: "a.com", 4: "https://a.com/1", 26: "<PAGE_TITLE>One</PAGE_TITLE>" }),
    row({ 0: "e2", 1: "20260830190000", 3: "a.com", 4: "https://a.com/2", 26: "<PAGE_TITLE>Two</PAGE_TITLE>" }) + "\r",
    " ",
    "   ",
    row({ 0: "e3", 1: "20260830190000", 3: "a.com", 4: "https://a.com/3 x", 26: "<PAGE_TITLE>Three\u000bthree</PAGE_TITLE>" }),
    " ",
    "",
  ].join("\n"),
  titles: [
    row({ 0: "x1", 1: "20260830190000", 26: "<PAGE_TITLE>Fish &amp;amp; chips &#128512; &#x41; &bogus; &#0; &#xD800;</PAGE_TITLE>" }),
    row({ 0: "x2", 1: "20260830190000", 26: "<PAGE_TITLE>  </PAGE_TITLE>" }),
    row({ 0: "x3", 1: "20260830190000", 26: "<PAGE_TITLE>first</PAGE_TITLE><PAGE_TITLE>second</PAGE_TITLE>" }),
    row({ 0: "x4", 1: "20260830190000", 26: "<PAGE_TITLE>unclosed" }),
    row({ 0: "x5", 1: "20260830190000", 26: "<PAGE_TITLE>multi\nline</PAGE_TITLE>" }),
    row({ 0: "x6", 1: "20260830190000", 3: "İSTANBUL.COM ΑΑΣ.GR", 4: " https://x.com/y " }),
  ].join("\n"),
  bom: "﻿" + row({ 0: "b1", 1: "20260830190000", 3: "a.com", 4: "https://a.com/b" }),
  not_gkg_html: "<html><body>Service unavailable</body></html>",
  not_gkg_empty: "",
  not_gkg_blank_lines: "\n\n  \n",
  one_short_row_only: "a\tb\tc",
};

const csvFiles: Record<string, string> = {};
for (const name of ["20260830190000.gkg.csv", "20260830190000-malformed.gkg.csv"]) {
  csvFiles[name] = readFileSync(resolve(fixtures, "gkg", name), "utf-8");
}
const gkgParse = Object.fromEntries(
  [...Object.entries(csvFiles), ...Object.entries(csvInline)].map(([name, csv]) => [
    name,
    {
      csv: name in csvFiles ? undefined : csv,
      result: attempt(() => parseGkgCsv(csv).map((r) => ({ ...r, publishedAt: iso(r.publishedAt) }))),
    },
  ]),
);

// --- GKG window arithmetic -------------------------------------------------------------------------------------------

const lastUpdate = (url: string) => `150383 abc123 http://data.gdeltproject.org/gdeltv2/20260830190000.export.CSV.zip\n80 def ${url}\n`;
const GKG_ENDPOINT = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt";
const resolveCases: { lastUpdate: string; endpoint: string }[] = [
  { lastUpdate: lastUpdate("http://data.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: "a b http://data.gdeltproject.org/x.export.CSV.zip\nc d http://data.gdeltproject.org/x.mentions.CSV.zip\n", endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("http://evil.example/gdeltv2/20260830190000.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("http://data.gdeltproject.org:8080/gdeltv2/20260830190000.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("http://data.gdeltproject.org/gdeltv2/notastamp.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("http://data.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip"), endpoint: "not a url" },
  { lastUpdate: lastUpdate("20260830190000.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: "    150 abc　http://data.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip  \n", endpoint: GKG_ENDPOINT },
  { lastUpdate: "", endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("http://data.gdeltproject.org/gdeltv2/123456789012345678.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("https://data.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
  { lastUpdate: lastUpdate("http://DATA.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip"), endpoint: GKG_ENDPOINT },
];
const resolved = resolveCases.map((input) => ({ ...input, result: attempt(() => resolveGkgWindowUrl(input.lastUpdate, input.endpoint)) }));

const stampPairs: [string | null, string][] = [
  ["20260830184500", "20260830190000"],
  ["20260830190000", "20260830190000"],
  ["20260830191500", "20260830190000"],
  ["20260830173000", "20260830190000"],
  ["20260830170000", "20260830190000"],
  ["20260830164500", "20260830190000"],
  ["20260830100000", "20260830190000"],
  [null, "20260830190000"],
  ["garbage", "20260830190000"],
  ["20260830184700", "20260830190000"],
  ["20260830184700", "20260830190730"],
  ["20260830185959", "20260830190730"],
  ["20260830184500", "20260830191500"],
  ["20260830184500", "20260830190100"],
  ["20260830180000", "20260830193000"],
  ["20260830180000", "20260830190800"],
  ["20260830180000", "20260830190730"],
  ["20260830180000", "20260830190729"],
  ["20261231234500", "20270101001500"],
  ["20240228234500", "20240229011500"],
  ["20260830190000", "garbage"],
  ["20260830190000", "00500101000000"],
  ["00500101000000", "20260830190000"],
  ["01000101000000", "01000101021500"],
  ["19691231234500", "19700101001500"],
  ["19691231235000", "19700101000730"],
];
const catchUp = stampPairs.map(([cursor, current]) => ({ cursor, current, result: attempt(() => planGkgCatchUp(cursor, current)) }));

const stampProbes = [
  "20260830190000", "20260830191500", "20260830193000", "20260830194500", "20260830190100", "20260830191501", "20260830190001",
  "20260830240000", "00500101000000", "garbage", "", null, "2026083019000", "202608301900000", "20260230000000",
];
const stampChecks = stampProbes.map((value) => ({ value, isWindow: isGkgWindowStamp(value), parsed: iso(parseGdeltStamp(value)) }));

const windowUrls = [
  { url: "http://data.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip", stamp: "20260830184500" },
  { url: "http://data.gdeltproject.org/gdeltv2/20260830190000.gkg.csv.zip?x=1#y", stamp: "20260830184500" },
  { url: "http://data.gdeltproject.org:8080/a/b/20260830190000.gkg.csv.zip", stamp: "20260830181500" },
].map((input) => ({ ...input, result: attempt(() => gkgWindowUrl({ url: input.url, stamp: "20260830190000" }, input.stamp)) }));

// --- GKG archives ----------------------------------------------------------------------------------------------------

const b64 = (bytes: Uint8Array) => Buffer.from(bytes).toString("base64");
const centralDirectory = (zip: Uint8Array) =>
  zip.findIndex((byte, i) => byte === 0x50 && zip[i + 1] === 0x4b && zip[i + 2] === 0x01 && zip[i + 3] === 0x02);
function withDeclaredSize(zip: Uint8Array, size: number): Uint8Array {
  const copy = zip.slice();
  new DataView(copy.buffer).setUint32(centralDirectory(copy) + 24, size, true);
  return copy;
}
const window = strToU8(csvFiles["20260830190000.gkg.csv"]);
const MAX_CSV = 32 * 1024 * 1024;
const archives: Record<string, Uint8Array> = {
  deflated: zipSync({ "20260830190000.gkg.csv": window }),
  stored: zipSync({ "20260830190000.gkg.csv": window }, { level: 0 }),
  upper_name: zipSync({ "20260830190000.GKG.CSV": window }),
  in_folder: zipSync({ "a/b/window.csv": window, "a/": new Uint8Array(0) }),
  no_csv: zipSync({ "readme.txt": strToU8("not a window") }),
  two_csv: zipSync({ "a.csv": window, "b.csv": window }),
  csv_and_other: zipSync({ "readme.txt": strToU8("x"), "a.csv": window }),
  bom_csv: zipSync({ "a.csv": strToU8("﻿" + csvFiles["20260830190000.gkg.csv"]) }),
  invalid_utf8: zipSync({ "a.csv": Uint8Array.from([0x61, 0xff, 0xc3, 0x28, 0xe2, 0x82, 0x0a, 0x62]) }),
  empty_csv: zipSync({ "a.csv": new Uint8Array(0) }),
  declared_oversized: withDeclaredSize(zipSync({ "a.csv": strToU8("one row") }), MAX_CSV + 1),
  declared_at_ceiling: withDeclaredSize(zipSync({ "a.csv": strToU8("one row") }), MAX_CSV),
  // The central directory can lie in the other direction: 32 MiB + 1 actual bytes, declared 1.
  stored_lies_small: withDeclaredSize(zipSync({ "a.csv": new Uint8Array(MAX_CSV + 1) }, { level: 0 }), 1),
  deflated_lies_small: withDeclaredSize(zipSync({ "a.csv": new Uint8Array(MAX_CSV + 1) }), 1),
  deflated_at_ceiling: zipSync({ "a.csv": new Uint8Array(MAX_CSV) }),
  not_a_zip: strToU8("<html>Service unavailable</html>"),
  empty: new Uint8Array(0),
  truncated: zipSync({ "a.csv": window }).slice(0, 40),
  header_only: zipSync({ "a.csv": window }).slice(0, zipSync({ "a.csv": window }).length - 30),
};
const archiveResults = Object.fromEntries(
  Object.entries(archives).map(([name, bytes]) => {
    const result = attempt(() => readGkgArchive(bytes));
    // The ceiling cases would be tens of MB of zeros as text, so only the length and a checksum-free prefix are recorded.
    const recorded = "value" in result ? { length: result.value.length, prefix: result.value.slice(0, 80), bom: result.value.startsWith("﻿"), replaced: (result.value.match(/�/g) ?? []).length } : result;
    // Archives over a megabyte (the ceiling cases) are rebuilt by the test from `build`, not committed.
    return [name, { zip: bytes.length > 1_000_000 ? undefined : b64(bytes), bytes: bytes.length, result: recorded }];
  }),
);

// --- DOC -------------------------------------------------------------------------------------------------------------

const docEndpoints = [
  "https://api.gdeltproject.org/api/v2/doc/doc?query=nvidia&timespan=1d",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=nvidia%20amd&mode=timelinevol&format=html&maxrecords=5&sort=datedesc",
  "https://api.gdeltproject.org/api/v2/doc/doc?mode=x&query=theme%3AECON_STOCKMARKET&mode=y&mode=z",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=a+b&query=c",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=caf%C3%A9+%E2%9C%93&x=%7E~*'()!",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=x#frag",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=%20%20",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=",
  "https://api.gdeltproject.org/api/v2/doc/doc?query",
  "https://api.gdeltproject.org/api/v2/doc/doc",
  "https://api.gdeltproject.org/api/v2/doc/doc?",
  "https://api.gdeltproject.org/api/v2/doc/doc?query=%u00e9&b=%zz&c=%",
  "http://[::1]:9/doc?query=x",
  "not a url",
  "",
];
const docUrls = docEndpoints.map((endpoint) => ({ endpoint, result: attempt(() => docRequestUrl(endpoint)) }));

const artlist = readFileSync(resolve(fixtures, "doc/artlist.json"), "utf-8");
const capped = readFileSync(resolve(fixtures, "doc/artlist-capped.json"), "utf-8");
const long = "x".repeat(250);
const docBodies: Record<string, string> = {
  empty: "",
  blank: " \n\t ",
  plain_notice: "Please limit requests to one every 5 seconds or contact kalev.leetaru5@gmail.com for bulk access.",
  html: "<html>\n  <body>   Blocked   </body>\n</html>",
  long_notice: long,
  long_astral: "a".repeat(199) + "\u{1F600}" + "tail",
  long_astral_edge: "a".repeat(198) + "\u{1F600}" + "tail",
  exactly_200: "b".repeat(200),
  ws_run: "a     b",
  array: "[1,2]",
  null: "null",
  number: "5",
  string: '"x"',
  nan: '{"articles": NaN}',
  infinity: '{"articles": [Infinity]}',
  trailing_comma: '{"articles": [],}',
  single_quotes: "{'articles': []}",
  bom: '﻿{"articles": []}',
  json_ws: ' \n\t\r{"articles": []} \n',
  nbsp_wrapped: ' {"articles": []}',
  no_key: "{}",
  other_key: '{"x": 1}',
  articles_null: '{"articles": null}',
  articles_object: '{"articles": {}}',
  articles_string: '{"articles": "none"}',
  empty_articles: '{"articles": []}',
  odd_records:
    '{"articles": [null, 5, "s", [], [{"url":"https://a.com/x"}], {"url": 7, "title": null, "seendate": 20260830}, {"url": "  ", "title": "\\t ", "seendate": ""}, {"url": " https://a.com/y ", "title": "Not Nvidia . Not AMD .\\u00a0\\n\\u2003x", "seendate": "20260830T211500Z"}, {"seendate": "2026-08-30 21:15:00"}, {"seendate": "20261330T211500Z"}, {"seendate": "00500830T211500Z"}, {"seendate": "20260830T211500Z extra 1"}, {"seendate": "\\u0662\\u0660\\u0662\\u0666"}]}',
  duplicate_keys: '{"articles": [], "articles": [{"url": "https://a.com/z", "title": "t", "seendate": "20260830T000000Z"}]}',
  big_exponent: '{"articles": [], "n": 1e999}',
  lone_surrogate_escape: '{"articles": [{"url": "https://a.com/s", "title": "bad \\ud800 title", "seendate": "20260830T000000Z"}]}',
  control_char: '{"articles": [{"title": "tab\there"}]}',
  artlist,
  capped,
};
const docParse = Object.fromEntries(
  Object.entries(docBodies).map(([name, body]) => [
    name,
    {
      body: name === "artlist" || name === "capped" ? undefined : body,
      result: attempt(() => parseDocArtList(body).map((a) => ({ ...a, seenAt: iso(a.seenAt) }))),
    },
  ]),
);

writeFileSync(
  resolve(__dirname, "../fixtures/ts_gdelt.json"),
  JSON.stringify({ gkgParse, resolved, catchUp, stampChecks, windowUrls, archives: archiveResults, docUrls, docParse }, null, 1) + "\n",
);
console.log(`gkgParse ${Object.keys(gkgParse).length}, archives ${Object.keys(archiveResults).length}, docParse ${Object.keys(docParse).length}`);
