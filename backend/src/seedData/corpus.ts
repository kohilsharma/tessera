import type { ConnectorKind } from "../entities/IngestionConnector";
import type { TermsClass } from "../entities/Publisher";
import { StoryCategory } from "../entities/Story";

// Hand-authored fixtures (ADR-0007): a reproducible, guaranteed-clean, known
// multi-source corpus for the demo — not live-clustered, so the browse
// experience never depends on ingestion or clustering quality.

export type SeedPublisher = { name: string; domain: string; termsClass: TermsClass };

// `licensed` across the board: every word of fixture text below is our own
// synthetic writing (ADR-0007), so serving it is a rights decision we can
// actually make. Since ADR-0032 that is also the default a connector's
// discovered publishers get — this list is no longer the exception it was.
export const SEED_PUBLISHERS: SeedPublisher[] = [
  { name: "Meridian Wire", domain: "meridianwire.example", termsClass: "licensed" },
  { name: "Harbor Press", domain: "harborpress.example", termsClass: "licensed" },
  { name: "Lattice Daily", domain: "latticedaily.example", termsClass: "licensed" },
  { name: "Northfield Record", domain: "northfieldrecord.example", termsClass: "licensed" },
  { name: "Cascade Bulletin", domain: "cascadebulletin.example", termsClass: "licensed" },
  { name: "Verity News", domain: "veritynews.example", termsClass: "licensed" },
  { name: "Outpost Journal", domain: "outpostjournal.example", termsClass: "licensed" },
  { name: "Fielding Times", domain: "fieldingtimes.example", termsClass: "licensed" },
];

// ADR-0018's ingestion surfaces, seeded so the Admin dashboard has real
// connectors to inspect and, from #39, real feeds to run.
export type SeedConnector = {
  name: string;
  kind: ConnectorKind;
  endpoint: string;
  enabled: boolean;
  feedProvidesFullText: boolean | null;
};

// The curated RSS list. ADR-0018 makes feed curation the cheapest lever on text
// quality, so each feed records the measured policy extraction needs: whether it
// supplies article bodies or only excerpts. This is connector configuration, not
// a text-length guess — NPR's content:encoded, for example, carries its excerpt
// plus image credit rather than the article body. Measurements are from
// 2026-08-30. Deliberately spread across world news, technology, science and
// security so the ingested corpus has more than one subject in it.
//
// These replace the `meridianwire.example` placeholder, which pointed at a domain
// that cannot resolve and was the only RSS connector.
const SEED_RSS_FEEDS: { name: string; endpoint: string; feedProvidesFullText: boolean }[] = [
  { name: "NPR World (RSS)", endpoint: "https://feeds.npr.org/1004/rss.xml", feedProvidesFullText: false },
  {
    name: "Ars Technica (RSS)",
    endpoint: "https://feeds.arstechnica.com/arstechnica/index",
    feedProvidesFullText: true,
  },
  { name: "NASA news releases (RSS)", endpoint: "https://www.nasa.gov/news-release/feed/", feedProvidesFullText: true },
  { name: "WSJ World News (RSS)", endpoint: "https://feeds.a.dj.com/rss/RSSWorldNews.xml", feedProvidesFullText: true },
  { name: "Krebs on Security (RSS)", endpoint: "https://krebsonsecurity.com/feed/", feedProvidesFullText: true },
  { name: "BBC News World (RSS)", endpoint: "https://feeds.bbci.co.uk/news/world/rss.xml", feedProvidesFullText: false },
  { name: "The Guardian World (RSS)", endpoint: "https://www.theguardian.com/world/rss", feedProvidesFullText: false },
  { name: "Al Jazeera (RSS)", endpoint: "https://www.aljazeera.com/xml/rss/all.xml", feedProvidesFullText: false },
  {
    name: "ScienceDaily Top Science (RSS)",
    endpoint: "https://www.sciencedaily.com/rss/top/science.xml",
    feedProvidesFullText: false,
  },
  { name: "TechCrunch (RSS)", endpoint: "https://techcrunch.com/feed/", feedProvidesFullText: false },
  // Chapter 03 of docs/archive/course/plans/: clustering needs two distinct publishers on the same
  // event, and chapter 06's coverage-balance ranking needs a leaning spread — the
  // ten feeds above cover left, lean-left and centre only, so the additions are big
  // outlets across the spectrum, several of them deliberately right-wing to balance
  // it. Every one resolves to a domain AllSides rates (publisherLeaning.ts).
  // feedProvidesFullText checked per feed 2026-09-08 by reading one item's
  // content:encoded/description: Fox ships the whole article, the rest excerpts.
  // Probed and rejected on the same date: Washington Post, The Hill and Washington
  // Times feeds answer but their article pages 403 the extractor; CNN's
  // edition_world feed serves years-old placeholder items; Newsmax and the Daily
  // Wire feeds do not answer as RSS at all.
  { name: "NBC News Top Stories (RSS)", endpoint: "https://feeds.nbcnews.com/nbcnews/public/news", feedProvidesFullText: false },
  { name: "CBS News World (RSS)", endpoint: "https://www.cbsnews.com/latest/rss/world", feedProvidesFullText: false },
  { name: "New York Post World News (RSS)", endpoint: "https://nypost.com/world-news/feed/", feedProvidesFullText: false },
  { name: "Fox News World (RSS)", endpoint: "https://feeds.foxnews.com/foxnews/world", feedProvidesFullText: true },
  { name: "Breitbart News (RSS)", endpoint: "https://www.breitbart.com/feed/", feedProvidesFullText: false },
  { name: "Daily Caller (RSS)", endpoint: "https://dailycaller.com/feed/", feedProvidesFullText: false },
];

export const SEED_CONNECTORS: SeedConnector[] = [
  // #41 built the GKG connector and #46 the DOC one, so all three of ADR-0018's
  // surfaces are runnable and enabled.
  {
    name: "GDELT GKG firehose",
    kind: "gdelt_gkg",
    // https, though ADR-0018 writes it as http: GDELT 301s to https anyway, and the
    // body of this file decides what the connector downloads next.
    endpoint: "https://data.gdeltproject.org/gdeltv2/lastupdate.txt",
    enabled: true,
    feedProvidesFullText: null,
  },
  {
    // #46: DOC answers a question rather than streaming a window, so the question
    // is the connector — it lives in the endpoint's query string. The seed owns
    // and converges that endpoint; the Admin API only controls `enabled`.
    //
    // `sourcelang:english` because everything downstream (Postgres FTS, the
    // embedding model, synthesis) is English. `sort=datedesc` so the 250-record cap
    // GDELT enforces drops the *oldest* matches rather than an arbitrary slice.
    // `mode`, `format` and `maxrecords` are not here: the connector sets them,
    // because the parser reads one output shape and the truncation check only means
    // anything at the maximum.
    //
    // This comment is the single place the scheme and the window are explained;
    // everywhere else that cares (`runConnector.ts`, `ingestion/doc.ts`, the tests,
    // AGENTS.md) points here rather than restating a measurement that moves.
    //
    // **Plaintext**, not https — the reason this connector had failed every run
    // (#60). TLS to this host is reset from the development network path while the
    // identical plaintext request answers 200; it is the path, not GDELT refusing a
    // caller, since a deliberately rapid plaintext request gets GDELT's own
    // rate-limit notice back. Nothing here is authenticated and only public metadata
    // crosses, so plaintext costs no secret. Re-measured 2026-09-01: http answers
    // 200 and does *not* redirect to https, which matters because the fetcher
    // follows redirects (`runConnector.ts`) — a 301 here would put the request
    // straight back on the reset path and fail the run loudly.
    //
    // **`timespan=3h`**, against two opposing bounds rather than one measurement:
    //   * *Below*: DOC's indexing lag is variable, so the window has to survive the
    //     bad case. Measured 2026-09-01 the same query answered 0 records over `1h`
    //     at one point and 77 over `1h` (newest record 27 minutes old) at another.
    //     A window near the 15-minute tick is empty by construction whenever GDELT
    //     falls behind; 3h is 12 ticks of overlap, and re-reading a window is what
    //     dedup is for.
    //   * *Above*: the 250-record cap is a silent ceiling on coverage — at the cap
    //     the run reports itself truncated and `sort=datedesc` drops the oldest
    //     matches, and there is no paging. Volume moves with the news: the same
    //     query answered 36 records over `3h` at one point on 2026-09-01 and 137 at
    //     another, with `6h` reaching 215 of 250. 3h keeps real headroom where 6h
    //     buys nothing dedup does not already give.
    name: "GDELT DOC API",
    kind: "gdelt_doc",
    endpoint:
      "http://api.gdeltproject.org/api/v2/doc/doc" +
      "?query=%28%22artificial%20intelligence%22%20OR%20semiconductor%29%20sourcelang%3Aenglish" +
      "&sort=datedesc&timespan=3h",
    enabled: true,
    feedProvidesFullText: null,
  },
  ...SEED_RSS_FEEDS.map(
    ({ name, endpoint, feedProvidesFullText }): SeedConnector => ({
      name,
      kind: "rss",
      endpoint,
      enabled: true,
      feedProvidesFullText,
    }),
  ),
  {
    // #47. Readability extraction, which reads Articles the feeds above already
    // stored rather than an address of its own — so the endpoint names the pass.
    // Non-null because every connector has one; a scheme no fetcher recognises,
    // because nothing should ever try to fetch it.
    name: "Readability full-text extraction",
    kind: "readability",
    endpoint: "internal:readability",
    enabled: true,
    feedProvidesFullText: null,
  },
];

export type SeedArticle = {
  title: string;
  url: string;
  publisherDomain: string;
  publishedAt: string;
  analysisText: string;
};

export type SeedStory = {
  slug: string;
  title: string;
  summary: string;
  category: StoryCategory;
  articles: SeedArticle[];
};

export const SEED_STORIES: SeedStory[] = [
  {
    slug: "advanced-packaging-capacity-race",
    title: "Chipmakers race to expand advanced packaging capacity",
    summary: "Three chipmakers announce new advanced-packaging lines to ease an AI-accelerator supply crunch.",
    category: "technology",
    articles: [
      {
        title: "Chipmaker breaks ground on new packaging plant",
        url: "https://meridianwire.example/articles/packaging-plant-groundbreaking",
        publisherDomain: "meridianwire.example",
        publishedAt: "2026-08-02T09:15:00Z",
        analysisText:
          "The company said the facility will add capacity for the advanced packaging techniques used in AI accelerators, with output expected in 2028. Halcyon Semiconductor broke ground at its Hsinchu site, where chief executive Dana Ilves said the line would supply accelerator customers directly.",
      },
      {
        title: "Rival foundry accelerates packaging investment",
        url: "https://latticedaily.example/articles/foundry-packaging-investment",
        publisherDomain: "latticedaily.example",
        publishedAt: "2026-08-03T14:40:00Z",
        analysisText:
          "A competing foundry confirmed it is moving up its own packaging expansion timeline, citing sustained demand from AI accelerator customers. Tessellate Foundry said work at its Dresden campus would start a quarter early, a decision operations director Ana Ruiz described as demand-led.",
      },
      {
        title: "Analysts flag packaging as the new bottleneck",
        url: "https://outpostjournal.example/articles/packaging-bottleneck-analysis",
        publisherDomain: "outpostjournal.example",
        publishedAt: "2026-08-05T11:00:00Z",
        analysisText:
          "Industry analysts said advanced packaging, not wafer fabrication, is now the tightest constraint on AI accelerator supply through 2027. Cardinal Research analyst Marisol Vance, briefing clients in Taipei, said Halcyon Semiconductor and Tessellate Foundry account for most of the planned capacity, with Northwind Cloud among the buyers competing for it.",
      },
    ],
  },
  {
    slug: "cloud-ai-inference-spending-surge",
    title: "Cloud providers report surge in AI inference spending",
    summary: "Major cloud providers disclose sharply higher inference infrastructure spending in quarterly filings.",
    category: "technology",
    articles: [
      {
        title: "Cloud provider lifts capital spending guidance",
        url: "https://harborpress.example/articles/cloud-capex-guidance",
        publisherDomain: "harborpress.example",
        publishedAt: "2026-08-06T13:00:00Z",
        analysisText:
          "The company raised its full-year capital spending guidance, attributing the increase to inference infrastructure for AI workloads. Northwind Cloud finance chief Peter Lindqvist gave the figure to analysts in Seattle, and said Halcyon Semiconductor had committed additional accelerator supply.",
      },
      {
        title: "Second cloud provider echoes higher inference spend",
        url: "https://veritynews.example/articles/second-cloud-inference-spend",
        publisherDomain: "veritynews.example",
        publishedAt: "2026-08-07T10:20:00Z",
        analysisText:
          "A second major provider reported similar increases in inference-related spending during its earnings call, describing demand as durable. Aurora Compute chief executive Neve Halloran told analysts from Dublin that inference demand was outpacing the company's own build-out.",
      },
    ],
  },
  {
    slug: "tariff-framework-talks",
    title: "Trade ministers meet to revise tariff framework",
    summary: "Trade ministers from several countries opened talks on revising a decade-old tariff framework.",
    category: "politics",
    articles: [
      {
        title: "Ministers open tariff framework talks",
        url: "https://northfieldrecord.example/articles/tariff-talks-open",
        publisherDomain: "northfieldrecord.example",
        publishedAt: "2026-08-08T08:00:00Z",
        analysisText:
          "Trade ministers began a two-day session aimed at revising tariff schedules that have not been updated in over a decade. Ingrid Solberg, who chairs the Adriatic Economic Council, opened the session in Geneva as the bloc's lead negotiator.",
      },
      {
        title: "Officials describe cautious optimism after first session",
        url: "https://cascadebulletin.example/articles/tariff-talks-first-session",
        publisherDomain: "cascadebulletin.example",
        publishedAt: "2026-08-08T19:30:00Z",
        analysisText:
          "Officials leaving the first session described the tone as cautiously optimistic, though several delegations flagged unresolved sticking points. Ingrid Solberg told reporters in Geneva that the Adriatic Economic Council would circulate a revised schedule in Brussels within the week.",
      },
    ],
  },
  {
    slug: "election-disclosure-rules-proposal",
    title: "Election oversight body proposes new disclosure rules",
    summary: "An election oversight body proposed rules requiring faster disclosure of campaign spending.",
    category: "politics",
    articles: [
      {
        title: "Oversight body unveils disclosure proposal",
        url: "https://fieldingtimes.example/articles/disclosure-proposal-unveiled",
        publisherDomain: "fieldingtimes.example",
        publishedAt: "2026-08-09T12:00:00Z",
        analysisText:
          "The proposal would shorten the window for disclosing large campaign expenditures from 30 days to 10. The Fairwater Electoral Commission published it in Wellington, where commissioner Priya Raman said the current window predates online fundraising.",
      },
      {
        title: "Campaign finance groups split on proposed rules",
        url: "https://meridianwire.example/articles/disclosure-rules-reaction",
        publisherDomain: "meridianwire.example",
        publishedAt: "2026-08-10T09:45:00Z",
        analysisText:
          "Reaction from campaign finance advocacy groups was mixed, with some calling the timeline still too slow and others warning of compliance burdens. The Civic Ledger Project called the ten-day window inadequate, while Priya Raman said the Fairwater Electoral Commission would take comment in Wellington until October.",
      },
    ],
  },
  {
    slug: "central-bank-holds-rates",
    title: "Central bank holds rates steady amid mixed inflation signals",
    summary: "The central bank held its benchmark rate steady, citing mixed signals in recent inflation data.",
    category: "business",
    articles: [
      {
        title: "Central bank keeps rate unchanged",
        url: "https://harborpress.example/articles/central-bank-rate-hold",
        publisherDomain: "harborpress.example",
        publishedAt: "2026-08-11T15:00:00Z",
        analysisText:
          "The central bank left its benchmark interest rate unchanged, noting that recent inflation readings had been inconsistent month to month. Bank of Halden governor Kofi Mensah said in Frankfurt that the committee wanted two more months of data before moving.",
      },
      {
        title: "Markets read rate hold as a dovish signal",
        url: "https://latticedaily.example/articles/rate-hold-market-reaction",
        publisherDomain: "latticedaily.example",
        publishedAt: "2026-08-11T21:10:00Z",
        analysisText:
          "Traders interpreted the decision and accompanying statement as a dovish signal, pushing short-term yields lower in after-hours trading. Desks in Zurich read Kofi Mensah's language as a shift, and Bank of Halden watchers moved their first-cut forecasts forward.",
      },
      {
        title: "Economists split on how long the pause lasts",
        url: "https://outpostjournal.example/articles/rate-pause-economist-views",
        publisherDomain: "outpostjournal.example",
        publishedAt: "2026-08-12T10:00:00Z",
        analysisText:
          "Economists surveyed after the decision disagreed on whether the pause would extend through year-end or give way to a cut as soon as next quarter. Cardinal Research economist Marisol Vance, speaking at a Frankfurt conference, was among those expecting the Bank of Halden to hold into the fourth quarter.",
      },
    ],
  },
  {
    slug: "retail-earnings-diverging-trends",
    title: "Retail earnings show diverging consumer spending trends",
    summary: "Retailers reported diverging results, with discount chains outperforming mid-market peers.",
    category: "business",
    articles: [
      {
        title: "Discount retailer beats estimates on traffic growth",
        url: "https://veritynews.example/articles/discount-retailer-earnings-beat",
        publisherDomain: "veritynews.example",
        publishedAt: "2026-08-13T13:30:00Z",
        analysisText:
          "The discount retailer reported same-store sales growth well above estimates, citing increased foot traffic from higher-income shoppers. Bellmark Stores said traffic rose fastest in Chicago, and chief executive Rosa Aguilar credited trade-down from mid-market rivals such as the Ardenne Group.",
      },
      {
        title: "Mid-market chain cuts full-year outlook",
        url: "https://northfieldrecord.example/articles/midmarket-chain-outlook-cut",
        publisherDomain: "northfieldrecord.example",
        publishedAt: "2026-08-13T18:00:00Z",
        analysisText:
          "A mid-market retail chain lowered its full-year sales outlook, pointing to softer demand for discretionary categories. The Ardenne Group, based in Atlanta, said the softness began in July; Cardinal Research analyst Marisol Vance called the gap with Bellmark Stores the widest in three years.",
      },
    ],
  },
  {
    slug: "room-temperature-superconductor-candidate",
    title: "Researchers report progress on room-temperature superconductor candidate",
    summary: "A university lab reported partial replication of a contested room-temperature superconductor claim.",
    category: "science",
    articles: [
      {
        title: "Lab reports partial replication of superconductor claim",
        url: "https://cascadebulletin.example/articles/superconductor-partial-replication",
        publisherDomain: "cascadebulletin.example",
        publishedAt: "2026-08-14T08:30:00Z",
        analysisText:
          "Researchers said they observed a resistance drop consistent with part of the original claim, but could not confirm the reported critical temperature. The measurements were made at the Meridian Institute of Technology in Uppsala by a group led by Amara Okonjo.",
      },
      {
        title: "Independent physicists urge caution on new results",
        url: "https://fieldingtimes.example/articles/superconductor-caution-urged",
        publisherDomain: "fieldingtimes.example",
        publishedAt: "2026-08-15T11:15:00Z",
        analysisText:
          "Physicists not involved in the study cautioned that partial replication does not confirm room-temperature superconductivity and called for further review. Halvard Reyes, a condensed-matter physicist in Zurich, said the Meridian Institute of Technology data was too noisy to settle the question, and Amara Okonjo agreed further runs were needed.",
      },
    ],
  },
  {
    slug: "lunar-resupply-mission-date",
    title: "Space agency sets date for next lunar resupply mission",
    summary: "A space agency confirmed the launch window for its next uncrewed lunar resupply mission.",
    category: "science",
    articles: [
      {
        title: "Agency confirms lunar resupply launch window",
        url: "https://meridianwire.example/articles/lunar-resupply-launch-window",
        publisherDomain: "meridianwire.example",
        publishedAt: "2026-08-16T07:00:00Z",
        analysisText:
          "The agency confirmed a two-week launch window for its next uncrewed resupply mission to the lunar surface outpost. The Continental Space Agency set the window from its Kourou launch site, with mission director Elena Marchetti confirming the vehicle had cleared review.",
      },
      {
        title: "Mission will carry expanded science payload",
        url: "https://harborpress.example/articles/lunar-mission-science-payload",
        publisherDomain: "harborpress.example",
        publishedAt: "2026-08-16T16:45:00Z",
        analysisText:
          "Beyond routine resupply cargo, the mission will carry an expanded set of science instruments for surface radiation monitoring. The instruments were built by the Meridian Institute of Technology and integrated in Toulouse, where mission director Elena Marchetti said the Continental Space Agency had added a second dosimeter.",
      },
    ],
  },
  {
    slug: "vaccine-formulation-review",
    title: "Health regulators review updated vaccine formulation",
    summary: "Health regulators opened a review of an updated seasonal vaccine formulation ahead of the fall season.",
    category: "health",
    articles: [
      {
        title: "Regulators open review of updated formulation",
        url: "https://latticedaily.example/articles/vaccine-formulation-review-opens",
        publisherDomain: "latticedaily.example",
        publishedAt: "2026-08-17T09:00:00Z",
        analysisText:
          "The review will assess updated strain targeting ahead of the fall vaccination season, with a decision expected within six weeks. The Federal Medicines Board opened it in Basel, where medical director Yusuf Haddad said Vantis Biologics had met the filing deadline.",
      },
      {
        title: "Manufacturer submits updated trial data",
        url: "https://outpostjournal.example/articles/vaccine-manufacturer-trial-data",
        publisherDomain: "outpostjournal.example",
        publishedAt: "2026-08-18T13:20:00Z",
        analysisText:
          "The manufacturer submitted additional trial data on the updated formulation's immune response in older adults as part of the review. Vantis Biologics filed the data from Amsterdam, and the Federal Medicines Board asked its clinical reviewers for an opinion by October; Yusuf Haddad said no advisory meeting was scheduled.",
      },
    ],
  },
  {
    slug: "coastal-flood-defense-investment",
    title: "Coastal cities accelerate flood-defense investment",
    summary: "Several coastal cities announced accelerated timelines for flood-defense infrastructure projects.",
    category: "world",
    articles: [
      {
        title: "City accelerates seawall construction timeline",
        url: "https://veritynews.example/articles/seawall-construction-accelerated",
        publisherDomain: "veritynews.example",
        publishedAt: "2026-08-19T10:00:00Z",
        analysisText:
          "City officials moved up the completion date for a seawall project by two years, citing updated flood-risk modeling. The Harborline Water Authority set the new date for Rotterdam, and city engineer Lena Brandt said the revised model added half a metre to the design surge.",
      },
      {
        title: "Neighboring city commits new flood-defense funding",
        url: "https://northfieldrecord.example/articles/flood-defense-funding-commitment",
        publisherDomain: "northfieldrecord.example",
        publishedAt: "2026-08-19T20:10:00Z",
        analysisText:
          "A neighboring coastal city separately committed new funding toward flood-defense infrastructure, following similar risk-modeling updates. Hamburg approved the funding after the Harborline Water Authority shared its data, and city engineer Lena Brandt said the two cities would tender the works jointly.",
      },
    ],
  },
  {
    slug: "regional-ceasefire-talks-resume",
    title: "Regional ceasefire talks resume after weeks of stalemate",
    summary: "Mediators announced that stalled regional ceasefire talks had resumed after several weeks.",
    category: "world",
    articles: [
      {
        title: "Mediators announce resumed ceasefire talks",
        url: "https://cascadebulletin.example/articles/ceasefire-talks-resume",
        publisherDomain: "cascadebulletin.example",
        publishedAt: "2026-08-20T07:30:00Z",
        analysisText:
          "Mediators said both delegations had agreed to resume talks after a five-week stalemate, without disclosing what changed. Tomas Weller, the mediator appointed by the Levant Contact Group, convened the ceasefire round in Geneva and declined to say which side moved first.",
      },
      {
        title: "Delegations offer differing accounts of the breakthrough",
        url: "https://fieldingtimes.example/articles/ceasefire-breakthrough-accounts",
        publisherDomain: "fieldingtimes.example",
        publishedAt: "2026-08-21T12:00:00Z",
        analysisText:
          "The two delegations offered differing public accounts of what prompted the resumption, though both confirmed talks were ongoing. One delegation briefed reporters in Doha, the other through the Levant Contact Group, and Tomas Weller would not reconcile the accounts.",
      },
      {
        title: "Regional bloc welcomes resumption of talks",
        url: "https://meridianwire.example/articles/regional-bloc-welcomes-talks",
        publisherDomain: "meridianwire.example",
        publishedAt: "2026-08-21T18:40:00Z",
        analysisText:
          "A regional bloc issued a statement welcoming the resumption of talks and offered to host a further round if requested. The Adriatic Economic Council issued it from Brussels and said its own diplomats had informed Tomas Weller of the offer.",
      },
    ],
  },
  {
    slug: "championship-venues-finalized",
    title: "Host city finalizes venues ahead of international championship",
    summary: "The host city confirmed its final venue lineup for next year's international championship.",
    category: "sports",
    articles: [
      {
        title: "Host city confirms final venue lineup",
        url: "https://harborpress.example/articles/championship-venue-lineup-confirmed",
        publisherDomain: "harborpress.example",
        publishedAt: "2026-08-22T09:00:00Z",
        analysisText:
          "Organizers confirmed the final list of venues for next year's championship, including two newly built arenas. Officials in Lisbon named the two arenas, and Lisbon Organizing Committee president Sofia Duarte said no further venue changes were planned.",
      },
      {
        title: "Ticket sales open for confirmed venues",
        url: "https://latticedaily.example/articles/championship-ticket-sales-open",
        publisherDomain: "latticedaily.example",
        publishedAt: "2026-08-23T14:00:00Z",
        analysisText:
          "Ticket sales opened for the confirmed venues, with organizers reporting high early demand for the two newly built arenas. The Lisbon Organizing Committee said sales in Porto opened fastest, and Sofia Duarte confirmed a second release for the arenas in November.",
      },
    ],
  },
];
