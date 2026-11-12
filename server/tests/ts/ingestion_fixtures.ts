// Writes server/tests/fixtures/ts_ingestion.json: inputs and the values the reference TS code returns for them.
// Run (S01-19 recorded this command):
//   cd backend && TZ=UTC NODE_ENV=test npx tsx ../server/tests/ts/ingestion_fixtures.ts
// TZ=UTC matters: a date with no zone is read in the local zone, so the file is only portable if it was recorded in a known one.
// Nothing here is computed by the Python port; the pytest files only read the file.
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { canonicalizeUrl, normalizeTitle, publisherDomain } from "../../../backend/src/ingestion/canonicalUrl";
import { decodeEntities } from "../../../backend/src/ingestion/decodeEntities";
import { extractArticleText } from "../../../backend/src/ingestion/readability";
import { parseRssFeed } from "../../../backend/src/ingestion/rss";
import { ALLSIDES_RATED_DOMAINS, leaningFor } from "../../../backend/src/lib/publisherLeaning";

const backend = resolve(__dirname, "../../../backend");
const iso = (date: Date | null) => (date === null ? null : date.toISOString());

function parseOutcome(xml: string, base?: string) {
  try {
    const feed = parseRssFeed(xml, base);
    return {
      channelTitle: feed.channelTitle,
      lastBuildDate: feed.lastBuildDate,
      items: feed.items.map((item) => ({ ...item, publishedAt: iso(item.publishedAt) })),
    };
  } catch (err) {
    return { error: err instanceof Error ? err.message : String(err) };
  }
}

const rss = (items: string, channel = "<title>Chan</title>") => `<rss version="2.0"><channel>${channel}${items}</channel></rss>`;
const atom = (entries: string, attrs = "", head = "<title>Feed</title>") =>
  `<feed xmlns="http://www.w3.org/2005/Atom"${attrs}>${head}${entries}</feed>`;

// Hand-written documents, each aimed at one rule of rss.ts.
const inline: Record<string, { xml: string; base?: string }> = {
  rdf: { xml: `<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" />` },
  not_xml: { xml: "this is not a feed" },
  empty: { xml: "" },
  atom_prefixed: {
    xml: `<?xml version="1.0"?>
      <a:feed xmlns:a="http://www.w3.org/2005/Atom" xml:base="https://news.example/">
        <a:title>Example News</a:title>
        <a:updated>2026-10-18T12:00:00Z</a:updated>
        <a:entry xml:base="stories/">
          <a:title>Atom story</a:title>
          <a:link rel="self" href="feed.xml" />
          <a:link rel="alternate" type="application/atom+xml" href="entry.xml" />
          <a:link href="item-1" />
          <a:published>2026-10-17T12:00:00Z</a:published>
          <a:updated>2026-10-18T12:00:00Z</a:updated>
          <a:content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">Before <b>bold</b> after.</div></a:content>
        </a:entry>
        <a:entry>
          <a:title>HTML story</a:title>
          <a:link href="html" />
          <a:updated>2026-10-18T13:00:00Z</a:updated>
          <a:content type="html"><![CDATA[<p>First &amp; useful.</p><script>discard this</script>]]></a:content>
        </a:entry>
        <a:entry>
          <a:title>Summary story</a:title>
          <a:link href="summary" />
          <a:updated>2026-10-18T14:00:00Z</a:updated>
          <a:summary type="html">&lt;p&gt;Summary text.&lt;/p&gt;</a:summary>
        </a:entry>
      </a:feed>`,
  },
  atom_text_html: {
    xml: `<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>Typed</title><content type="text/html">&lt;p&gt;Hello &amp;amp; world&lt;/p&gt;</content>
    </entry></feed>`,
  },
  atom_xhtml_script: {
    xml: atom(`<entry><title>X</title><link href="http://e.example/x"/><updated>2026-01-02T03:04:05Z</updated>
      <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">Keep <script>drop()</script> this <style>p{}</style>text</div></content></entry>`),
  },
  atom_base_chain: {
    xml: atom(
      `<entry xml:base="sub/"><title>T</title><link xml:base="deep/" href="page"/><updated>2026-01-02T03:04:05Z</updated><summary>S</summary></entry>
       <entry><title>U</title><link href="//other.example/x"/><updated>2026-01-02T03:04:05Z</updated><summary>S</summary></entry>
       <entry><title>V</title><link href="https://abs.example/v"/><updated>2026-01-02T03:04:05Z</updated></entry>`,
      ` xml:base="https://base.example/root/"`,
    ),
  },
  atom_base_arg: {
    xml: atom(`<entry><title>T</title><link href="rel/path"/><updated>2026-01-02T03:04:05Z</updated></entry>`),
    base: "https://feeds.example/dir/feed.xml",
  },
  atom_link_choice: {
    xml: atom(`<entry><title>T</title>
      <link rel="enclosure" href="https://e.example/a.mp3"/>
      <link rel="alternate" type="text/plain" href="https://e.example/plain"/>
      <link rel="alternate" type="text/html; charset=utf-8" href="https://e.example/html"/>
      <link rel="alternate" type="application/xhtml+xml" href="https://e.example/xhtml"/>
      <updated>2026-01-02T03:04:05Z</updated></entry>`),
  },
  atom_dates: {
    xml: atom(
      `<entry><title>P</title><link href="http://e.example/p"/><published>garbage</published><updated>2026-01-02T03:04:05Z</updated></entry>
       <entry><title>Q</title><link href="http://e.example/q"/><published>2026-02-02T00:00:00+05:30</published></entry>
       <entry><title>R</title><link href="http://e.example/r"/></entry>`,
    ),
  },
  atom_media_content: {
    xml: `<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/"><entry><title>M</title>
      <media:content url="http://e.example/m.jpg"/><link href="http://e.example/m"/><updated>2026-01-02T03:04:05Z</updated>
      <content>Real body</content></entry></feed>`,
  },
  atom_undeclared_prefix: {
    xml: `<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>U</title><link href="http://e.example/u"/><dc:creator>Z</dc:creator><updated>2026-01-02T03:04:05Z</updated></entry></feed>`,
  },
  atom_empty_parts: {
    xml: atom(`<entry><title></title><link href=""/><updated>2026-01-02T03:04:05Z</updated><content></content><summary>  </summary></entry>`),
  },
  atom_title_markup: {
    xml: atom(`<entry><title type="html">A &amp;amp; B</title><link href="http://e.example/t"/><updated>2026-01-02T03:04:05Z</updated></entry>`),
  },
  atom_feed_title_xhtml: {
    xml: `<feed xmlns="http://www.w3.org/2005/Atom"><title type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">Big <b>News</b></div></title><updated>2026-01-01T00:00:00Z</updated></feed>`,
  },
  rss_basic: {
    xml: rss(
      `<item><title>One</title><link>https://e.example/1</link><pubDate>Sun, 30 Aug 2026 11:23:58 -0400</pubDate><description>Desc one</description></item>
       <item><title>Two</title><guid>https://e.example/2</guid><dc:date xmlns:dc="http://purl.org/dc/elements/1.1/">2026-08-30T10:00:00Z</dc:date><description>Desc two</description></item>`,
      `<title>Chan</title><lastBuildDate>Sun, 30 Aug 2026 11:23:58 -0400</lastBuildDate>`,
    ),
  },
  rss_repeated_tags: {
    xml: rss(`<item><title>A</title><title>B</title><link>https://e.example/a</link><link>https://e.example/b</link><guid>https://e.example/g</guid><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>x</description></item>`),
  },
  rss_empty_and_missing: {
    xml: rss(`<item><title></title><link></link><guid>https://e.example/g</guid><pubDate>   </pubDate><description></description></item>
              <item><link>https://e.example/n</link></item>`),
  },
  rss_encoded_wins: {
    xml: rss(`<item><title>T</title><link>https://e.example/e</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate>
      <description>short</description><content:encoded xmlns:content="http://purl.org/rss/1.0/modules/content/"><![CDATA[<p>Long <b>body</b> &amp; more&nbsp;text &#8217;quoted&#8217; &#x2013; dash.</p><script>alert(1)</script><style>p{}</style><img src="x.gif"/>]]></content:encoded></item>`),
  },
  rss_entities: {
    xml: rss(`<item><title>Tom &amp; Jerry&#8217;s &lt;b&gt; &quot;q&quot; &apos;a&apos; &nbsp;sp &copy; &euro; &pound; &yen; &cent; &reg; &inr; &#x263A; &#128512;</title>
      <link>https://e.example/ent</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>&lt;p&gt;Hi &amp;amp; bye &amp;lt;tag&amp;gt;&lt;/p&gt;</description></item>`),
  },
  rss_entities_unknown: {
    xml: rss(`<item><title>Unknown &hellip; entity &madeup; here</title><link>https://e.example/unk</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>d</description></item>`),
  },
  rss_cdata_mixed: {
    xml: rss(`<item><title>A <![CDATA[B & C]]> D</title><link>https://e.example/cd</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description><![CDATA[ padded ]]></description></item>`),
  },
  rss_nested_child_in_title: {
    xml: rss(`<item><title><b>Bold</b> title</title><link>https://e.example/nc</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>d</description></item>`),
  },
  rss_attributes_ignored: {
    xml: rss(`<item><title type="plain">Attr title</title><link rel="x">https://e.example/at</link><guid isPermaLink="false">ignored-if-link</guid><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description lang="en">d</description></item>`),
  },
  rss_single_item_and_none: { xml: rss("") },
  rss_numeric_text: {
    xml: rss(`<item><title>12345</title><link>https://e.example/num</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>0042</description></item>`),
  },
  rss_html_whitespace: {
    xml: rss(`<item><title>  Spaced   out
        title  </title><link>https://e.example/ws</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description><![CDATA[<p>one</p>  <p>two</p>\n\n<p>three four</p>]]></description></item>`),
  },
  rss_surrogate_and_range_entities: {
    xml: rss(`<item><title>S &#55357; &#xD800; &#1114112; &#9999999; &#x10FFFF; &#0; end</title><link>https://e.example/sur</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>d</description></item>`),
  },
  rss_double_decode_numeric_amp: {
    xml: rss(`<item><title>A &#38;amp; B &amp;amp; C &#38;lt; D</title><link>https://e.example/dd</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description>d</description></item>`),
  },
  rss_doctype_and_comment_and_pi: {
    xml: `<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "expanded">]><!-- c --><rss version="2.0"><channel><title>T &x;</title><?pi data?><item><!-- inner --><title>Tt</title><link>https://e.example/dt</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate></item></channel></rss>`,
  },
  rss_crlf_and_tabs: {
    xml: "<rss><channel><title>T</title>\r\n<item>\r\n<title>Line\r\nbreak\ttab</title>\r<link>https://e.example/crlf</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate></item></channel></rss>",
  },
  rss_self_closing_variants: {
    xml: `<rss><channel><title>T</title><item><title>Sc</title><link>https://e.example/sc</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate><description/><guid/><enclosure url="x" /><br/></item></channel></rss>`,
  },
  rss_unclosed_and_stray_close: {
    xml: `<rss><channel><title>T</title><item><title>Unclosed<link>https://e.example/uc</link><pubDate>Sun, 30 Aug 2026 11:23:58 GMT</pubDate></item></channel></rss>`,
  },
  rss_two_channels: {
    xml: `<rss><channel><title>A</title><item><title>X</title><link>https://e.example/x</link></item></channel><channel><title>B</title></channel></rss>`,
  },
  rss_channel_text_only: { xml: `<rss><channel>just text</channel></rss>` },
  rss_empty_channel: { xml: `<rss><channel></channel></rss>` },
  rss_item_text_only: { xml: `<rss><channel><title>T</title><item>just text</item></channel></rss>` },
  rss_no_channel_title: { xml: `<rss><channel><item><title>T</title></item></channel></rss>` },
  rss_prefixed_rss_root: {
    xml: `<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>C</title><item><title>T</title><link>https://e.example/p</link><dc:date>2026-08-30T10:00:00+02:00</dc:date></item></channel></rss>`,
  },
};

// The inputs are copied to server/tests/fixtures/ingestion/ so the Python tests outlive backend/.
const fixtureDir = resolve(backend, "tests/fixtures/rss");
const rssFixtures: Record<string, unknown> = {};
for (const name of readdirSync(fixtureDir).sort()) {
  rssFixtures[name] = parseOutcome(readFileSync(resolve(fixtureDir, name), "utf8"), `https://feeds.example/${name}`);
}
const inlineOut: Record<string, unknown> = {};
for (const [name, { xml, base }] of Object.entries(inline)) inlineOut[name] = { xml, base: base ?? null, result: parseOutcome(xml, base) };

const urls = [
  "https://www.bbc.co.uk/news/articles/abc?at_medium=RSS&at_campaign=rss",
  "https://example.com/story/#0",
  "https://example.com/?utm_source=feed&id=7",
  "https://example.com/a?b=2&a=1",
  "https://example.com/a?a=1&b=2",
  "/news/articles/abc",
  "javascript:alert(1)",
  "  https://example.com/padded  ",
  "HTTPS://EXAMPLE.COM/Path/With/CAPS",
  "http://example.com:80/default-port",
  "https://example.com:443/default-port",
  "https://example.com:8443/other-port",
  "https://example.com/a/../b/./c",
  "https://example.com/a//b///",
  "https://example.com/trailing///",
  "https://example.com/",
  "https://example.com",
  "https://example.com?x=1",
  "https://example.com/p?q=a b&r=c%20d&s=%7E~&t=é&u=+&v=%2B",
  "https://example.com/p?q=a+b&q=a%20b",
  "https://example.com/p?a=1&a=0&b",
  "https://example.com/p?=empty&&x=",
  "https://example.com/p?UTM_SOURCE=x&At_Medium=y&FBCLID=z&Gclid=1&sh=1&keep=1",
  "https://example.com/p?ito=1&cmpid=2&ncid=3&smid=4&mc_cid=5&mc_eid=6&igshid=7",
  "https://example.com/p?utm=1&atx=2&at=3&utm_=4&at_=5",
  "https://example.com/p?only_utm_source=1",
  "https://example.com/pa th/é?x=é#frag",
  "https://example.com/%7Euser/%2f/%E2%82%AC",
  "https://EXAMPLE.com./trailing-dot",
  "https://münchen.example/straße",
  "https://xn--mnchen-3ya.example/x",
  "https://user:pass@example.com/secret",
  "https://[::1]/ipv6",
  "https://192.168.0.1/ip",
  "https://0x7f.1/weird-ip",
  "https://example.com/a?b=1#",
  "https://example.com/#",
  "http://",
  "https://",
  "ftp://example.com/file",
  "mailto:a@b.example",
  "//example.com/protocol-relative",
  "https:example.com/missing-slashes",
  "https:///three-slashes.example/x",
  "https://exa mple.com/",
  "https://example.com/a\\b\\c",
  "https://example.com/\t\nx",
  "",
  "   ",
  "https://www.npr.org/2026/08/30/story",
  "https://npr.org/2026/08/30/story",
  "https://edition.cnn.com/world?utm_source=x",
];
const canonical = urls.map((raw) => {
  const out = canonicalizeUrl(raw);
  return { raw, canonical: out, domain: out === null ? null : publisherDomain(out) };
});

const titles = [
  "Iceland votes against restarting EU membership talks",
  "  Spaced   Out!!  ",
  "Curly ‘quotes’ and — dashes",
  "Straße ÉCOLE İstanbul ǅ ﬁ",
  "Numbers 123 and ٣٤ (arabic-indic) and ½",
  "日本語のタイトル　全角スペース",
  "emoji \u{1F600} test",
  "ΑΣ ΑΣΑΣ final sigma Σ",
  " nbsp edges ",
  "",
];
const normalized = titles.map((title) => ({ title, normalized: normalizeTitle(title) }));

const entityInputs = [
  "plain",
  "a &amp; b &lt; c &gt; d &quot;e&quot; &apos;f&apos; &nbsp;g",
  "&AMP; &Lt; &NBSP; &Quot;",
  "&amp;lt; &amp;amp; &#38;amp;",
  "&#8217;&#x2019;&#X2019;&#0;&#x0;&#55357;&#xD83D;&#1114112;&#x110000;&#128512;&#x1F600;",
  "&#0000065; &#x00000041; &#99999999999999999999;",
  "&unknown; &hellip; &copy;",
  "no semicolon &amp and &#65",
  "&#65;&#x41;&#x4a;&#X4A;",
  "bare & ampersand &",
];
const entities = entityInputs.map((input) => ({ input, decoded: decodeEntities(input) }));

const dates = [
  "Sun, 30 Aug 2026 11:23:58 -0400",
  "Sun, 30 Aug 2026 15:31:58 GMT",
  "Sun, 30 Aug 2026 15:31:58 +0000",
  "Sun, 30 Aug 2026 10:31:58 EST",
  "Sun, 30 Aug 2026 10:31:58 EDT",
  "Sun, 30 Aug 2026 10:31:58 CST",
  "Sun, 30 Aug 2026 10:31:58 CDT",
  "Sun, 30 Aug 2026 10:31:58 MST",
  "Sun, 30 Aug 2026 10:31:58 MDT",
  "Sun, 30 Aug 2026 10:31:58 PST",
  "Sun, 30 Aug 2026 10:31:58 PDT",
  "Sun, 30 Aug 2026 10:31:58 UT",
  "Sun, 30 Aug 2026 10:31:58 UTC",
  "Sun, 30 Aug 2026 10:31:58 Z",
  "Sun, 30 Aug 2026 10:31:58 BST",
  "Sun, 30 Aug 2026 10:31:58 +0530",
  "Sun, 30 Aug 2026 10:31:58 -0000",
  "Sun, 30 Aug 2026 10:31:58",
  "Sun, 30 Aug 2026 10:31 GMT",
  "30 Aug 2026 10:31:58 GMT",
  "Sun, 30 Aug 26 10:31:58 GMT",
  "Sun, 30 Aug 99 10:31:58 GMT",
  "Sun, 30 Aug 49 10:31:58 GMT",
  "Sun, 30 Aug 50 10:31:58 GMT",
  "sun, 30 aug 2026 10:31:58 gmt",
  "Mon, 30 Aug 2026 10:31:58 GMT",
  "Sun, 31 Sep 2026 10:31:58 GMT",
  "Sun, 30 Feb 2026 10:31:58 GMT",
  "Sun, 30 Aug 2026 24:00:00 GMT",
  "Sun, 30 Aug 2026 25:00:00 GMT",
  "Sunday, 30-Aug-2026 10:31:58 GMT",
  "Sun Aug 30 2026 10:31:58 GMT+0200 (CEST)",
  "Sun Aug 30 10:31:58 2026",
  "2026-08-30T10:31:58Z",
  "2026-08-30T10:31:58.123Z",
  "2026-08-30T10:31:58+02:00",
  "2026-08-30T10:31:58+0200",
  "2026-08-30T10:31:58",
  "2026-08-30T10:31",
  "2026-08-30",
  "2026-08",
  "2026",
  "2026-08-30 10:31:58",
  "2026-08-30 10:31:58Z",
  "2026-08-30 10:31:58 +02:00",
  "2026/08/30",
  "08/30/2026",
  "8/30/2026 10:31 PM",
  "August 30, 2026",
  "Aug 30, 2026 10:31:58 GMT",
  "30 August 2026",
  "garbage",
  "",
  "   ",
  "Sun, 30 Aug 2026 10:31:58 GMT garbage",
  "Sun, 30 Aug 2026 10:31:58 XYZ",
  "0",
  "1788000000000",
  "+002026-08-30T00:00:00Z",
  "2026-13-01",
  "2026-08-32",
  "2026-02-30",
  "2026-08-30T24:00:00Z",
];
const dateOut = dates.map((raw) => {
  const parsed = new Date(raw);
  return { raw, iso: Number.isNaN(parsed.getTime()) ? null : parsed.toISOString() };
});

function extract(html: string): { text: string | null } | { error: string } {
  try {
    return { text: extractArticleText(html) };
  } catch (err) {
    return { error: err instanceof Error ? err.message : String(err) };
  }
}

const readabilityDir = resolve(backend, "tests/fixtures/readability");
const readability: Record<string, unknown> = {};
for (const name of readdirSync(readabilityDir).sort()) {
  readability[name] = extract(readFileSync(resolve(readabilityDir, name), "utf8"));
}
const longBody = (n: number) => `<html><body><article>${"<p>" + "Reporting sentence number one is long enough. ".repeat(n) + "</p>"}</article></body></html>`;
const readabilityInline: Record<string, { html: string; result: unknown }> = {};
for (const [name, html] of Object.entries({
  empty: "",
  short: "<html><body><article><p>Too short.</p></article></body></html>",
  long: longBody(30),
  entities_and_unicode: `<html><body><article><p>${"Café “quoted” &amp;  nbsp em &lt;tag&gt; \u{1F600}. ".repeat(40)}</p></article></body></html>`,
  borderline: longBody(13),
})) {
  readabilityInline[name] = { html, result: extract(html) };
}

const leanings = Object.keys(ALLSIDES_RATED_DOMAINS).concat([
  "edition.cnn.com", "news.bbc.co.uk", "WWW.NPR.ORG", "notfoxnews.com", "foxnews.com.evil.example", "example.com", "www.bbc.co.uk", "",
]);
const leaning = leanings.map((domain) => ({ domain, leaning: leaningFor(domain) }));

writeFileSync(
  resolve(__dirname, "../fixtures/ts_ingestion.json"),
  JSON.stringify(
    { rssFixtures, inline: inlineOut, canonical, normalized, entities, dates: dateOut, readability, readabilityInline, leaning, allsides: ALLSIDES_RATED_DOMAINS },
    null,
    1,
  ) + "\n",
);
