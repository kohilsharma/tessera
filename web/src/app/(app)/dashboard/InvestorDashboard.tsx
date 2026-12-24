"use client";

// Ported unchanged from frontend/src/pages/InvestorDashboard.tsx (S01-16).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Menu } from "@base-ui-components/react/menu";
import { Plus, Trash, TrendDown, TrendUp } from "@phosphor-icons/react";
import {
  addToWatchlist,
  getInvestorDashboard,
  removeFromWatchlist,
  type CoverageSpectrum,
  type InvestorDashboardData,
  type WatchlistDashboardItem,
} from "@/api/client";
import {
  DashboardOnward,
  DashboardPage,
  DashboardRegister,
  RegisterRow,
} from "@/components/dashboardArchetype";
import { QuoteSource } from "@/components/QuoteSource";
import { EmptyState, EntryList, ErrorState } from "@/components/uiStates";
import DashboardShell from "./DashboardShell";

// The composition of a Story's reporting, in words, because the numbers are the
// rank's own inputs and a rank nobody can see is a silent exclusion (chapter 06
// item 5). "2 rated, left and centre" over a publisher-unit spectrum. No
// publisher total here: the row's Publishers term is the one publisher number,
// and it is the post-collapse count the analysis gate reads — a second,
// pre-collapse total beside it would be two numbers for one word.
function coverageWords(spectrum: CoverageSpectrum): string {
  const rated = spectrum.left + spectrum.centre + spectrum.right;
  if (rated === 0) return "none rated";
  const sides = (["left", "centre", "right"] as const)
    .filter((band) => spectrum[band] > 0)
    .join(", ")
    .replace(/,([^,]*)$/, " and$1");
  return spectrum.unrated > 0 ? `${rated} rated, ${sides}, ${spectrum.unrated} unrated` : `${rated} rated, ${sides}`;
}

function compositionNote(spectrum: CoverageSpectrum): string {
  const composition = coverageWords(spectrum);
  // A blindspot is called out in words rather than left to be inferred from a
  // bar (DESIGN.md §8): the band named is the one doing the dominating — and
  // buildCoverageSpectrum only ever names left or right — so the side with
  // effectively nothing in it is its opposite.
  if (!spectrum.blindspot) return composition;
  const missing = spectrum.blindspot === "left" ? "right" : "left";
  return `${composition}. Blindspot: effectively nothing from the ${missing}.`;
}

function WatchlistRegister({
  items,
  total,
  widest,
  sectors,
  onRemove,
  removing,
  onAdd,
  adding,
  error,
}: {
  items: WatchlistDashboardItem[];
  total: number;
  widest: number;
  sectors: InvestorDashboardData["sectors"];
  onRemove: (id: string) => void;
  removing: boolean;
  onAdd: (value: string) => void;
  adding: boolean;
  error: Error | null;
}) {
  // The menu offers the sectors not already tracked; a tracked one has a row of
  // its own and offering it again would only ever answer 409.
  const tracked = new Set(items.filter((item) => item.kind === "sector").map((item) => item.value));
  const offered = sectors.filter((sector) => !tracked.has(sector.category));

  return (
    <DashboardRegister
      heading="Your watchlist"
      folio={`Showing ${items.length} of ${total} tracked`}
      command={
        offered.length > 0 ? (
          <Menu.Root>
            <Menu.Trigger className="record-command" disabled={adding}>
              <Plus aria-hidden size={16} /> Add
            </Menu.Trigger>
            <Menu.Portal>
              <Menu.Positioner align="end" className="watchlist-menu-positioner">
                <Menu.Popup className="watchlist-menu" aria-label="Track a sector">
                  {offered.map((sector) => (
                    <Menu.Item key={sector.category} onClick={() => onAdd(sector.category)}>
                      {sector.category} · {sector.storyCount} stories
                    </Menu.Item>
                  ))}
                </Menu.Popup>
              </Menu.Positioner>
            </Menu.Portal>
          </Menu.Root>
        ) : null
      }
    >
      {items.length === 0 ? (
        <EmptyState>
          <p>No Tickers or sectors are tracked yet. Add a sector from the menu, or open a Story and add its Ticker from the market panel.</p>
        </EmptyState>
      ) : (
        <EntryList>
          {items.map((item) => {
            // A Ticker opens the reporting behind it (chapter 06 item 4); a
            // sector opens the Stories filed under it.
            const quote = item.quote;
            const rising = quote ? quote.change >= 0 : true;
            return (
              <RegisterRow
                key={item.id}
                name={item.value}
                to={item.kind === "sector" ? `/stories?category=${item.value}` : `/search?ticker=${item.value}`}
                // The sector measure bar: sized against the widest-covered
                // sector, on a row the reader chose to follow — a comparison of
                // things they track, not a page-filling rollup.
                measure={item.kind === "sector" ? (item.coverage?.articleCount ?? 0) / widest : undefined}
                meta={
                  item.kind === "sector"
                    ? [
                        { term: "Stories", value: item.coverage?.storyCount ?? 0 },
                        { term: "Articles", value: item.coverage?.articleCount ?? 0 },
                        { term: "Analysed", value: item.coverage?.analysedCount ?? 0 },
                        { term: "Coverage", value: item.coverage ? coverageWords(item.coverage.coverageSpectrum) : "none rated" },
                      ]
                    : [
                        ...(quote
                          ? [
                              { term: "Price", value: `$${quote.price.toFixed(2)}` },
                              {
                                term: "Day",
                                value: (
                                  <span className={rising ? "market-up" : "market-down"}>
                                    {rising ? <TrendUp aria-hidden size={16} /> : <TrendDown aria-hidden size={16} />}{" "}
                                    {quote.changePercent >= 0 ? "+" : ""}
                                    {quote.changePercent.toFixed(2)}%
                                  </span>
                                ),
                              },
                              // ADR-0036: a quote carries the name of who produced
                              // it, so a simulated Mock price can never read as
                              // though a market set it.
                              { term: "Source", value: <QuoteSource source={quote.source} /> },
                            ]
                          : [
                              {
                                term: "Quote",
                                value: item.quoteStatus === "unavailable" ? "Unavailable" : "No quote",
                              },
                            ]),
                        { term: "Stories", value: item.stats?.storyCount ?? 0 },
                        ...(item.stats?.lastUpdatedAt
                          ? [
                              {
                                term: "Updated",
                                value: (
                                  <time dateTime={item.stats.lastUpdatedAt}>
                                    {new Date(item.stats.lastUpdatedAt).toLocaleDateString()}
                                  </time>
                                ),
                              },
                            ]
                          : []),
                      ]
                }
                action={
                  <button
                    type="button"
                    aria-label={`Remove ${item.value} from watchlist`}
                    className="icon-command"
                    onClick={() => onRemove(item.id)}
                    disabled={removing}
                  >
                    <Trash aria-hidden size={18} />
                  </button>
                }
              />
            );
          })}
        </EntryList>
      )}
      {error && <ErrorState>Could not update your watchlist: {error.message}</ErrorState>}
    </DashboardRegister>
  );
}

// The Investor surface (#36): one watchlist register — Tickers and sectors the
// reader chose to follow, each row carrying what stands behind it — plus the
// route into the Investor Lens (#56): the Stories that hold citable reporting
// from two or more Publishers, ranked by coverage balance so the ones an
// analysis can actually compare come first. The sectors rollup still arrives in
// the payload (the Add menu is built from it), but it is no longer a register of
// its own: it existed only to be a source for the watchlist, and the menu is
// that source without spending a page on it.
//
// Publishers, not newsrooms: the wire-copy collapse happens when an EvidenceSet is
// frozen, so a Story that turns out to be one report under two mastheads is listed here
// and refused on opening, with the reason stated on the record.
export default function InvestorDashboard() {
  const query = useQuery({ queryKey: ["dashboard", "investor"], queryFn: getInvestorDashboard });
  const queryClient = useQueryClient();
  const remove = useMutation({ mutationFn: removeFromWatchlist, onSuccess: () => queryClient.invalidateQueries({ queryKey: ["dashboard", "investor"] }) });
  const add = useMutation({ mutationFn: addToWatchlist, onSuccess: () => queryClient.invalidateQueries({ queryKey: ["dashboard", "investor"] }) });

  return (
    <DashboardShell query={query}>
      {(data) => {
        // Max, not total: the question a measure bar answers is which sector is
        // covered most, not what fraction of everything one sector is. Guarded
        // because an all-zero corpus would otherwise divide by nothing.
        const widest = Math.max(1, ...data.sectors.map((sector) => sector.articleCount));

        return (
          <DashboardPage
            role="investor"
            folio="Investor dashboard"
            title="Watchlist"
            dek="What you follow and what is ready to read comparatively. Counts are live, not forecasts."
          >
            <WatchlistRegister
              items={data.watchlist ?? []}
              total={data.watchlistTotal ?? data.watchlist?.length ?? 0}
              widest={widest}
              sectors={data.sectors}
              onRemove={(id) => remove.mutate(id)}
              removing={remove.isPending}
              onAdd={(value) => add.mutate({ kind: "sector", value })}
              adding={add.isPending}
              error={(remove.error ?? add.error) as Error | null}
            />

            <DashboardRegister
              heading="Ready to analyse"
              folio={`${data.comparableStories.length} ranked by coverage balance`}
            >
              <p className="record-prose">
                Stories with genuinely independent reporting from two or more Publishers after wire-copy collapse,
                ranked by how many rated sides cover them. An unrated Story still appears — it ranks below a balanced one.
              </p>
              {data.comparableStories.length === 0 ? (
                <EmptyState>
                  <p>
                    No Stories are ready to analyse yet. Clustering adds them as independent reporting arrives.
                  </p>
                </EmptyState>
              ) : (
                <EntryList>
                  {data.comparableStories.map((story) => (
                    <RegisterRow
                      key={story.id}
                      name={story.title}
                      to={`/stories/${story.id}`}
                      note={compositionNote(story.coverageSpectrum)}
                      meta={[
                        { term: "Sector", value: story.category },
                        { term: "Publishers", value: story.publisherCount },
                        {
                          term: "Last seen",
                          value: (
                            <time dateTime={story.lastSeenAt}>
                              {new Date(story.lastSeenAt).toLocaleDateString()}
                            </time>
                          ),
                        },
                      ]}
                    />
                  ))}
                </EntryList>
              )}
            </DashboardRegister>

            <DashboardOnward
              links={[
                { to: "/stories", label: "Browse Stories" },
                { to: "/search", label: "Search the corpus" },
                { to: "/briefs", label: "My Briefs" },
              ]}
            />
          </DashboardPage>
        );
      }}
    </DashboardShell>
  );
}
