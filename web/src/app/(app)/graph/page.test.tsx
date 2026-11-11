// First, so the next/navigation stub is registered before the page imports it.
import { nav, renderWithNavigation as renderWithProviders } from "@/test/navigation";
import { describe, expect, it, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Graph from "./page";
import type { GraphView } from "@/api/client";
import { jsonResponse } from "@/test/renderWithProviders";
import cytoscape from "cytoscape";

// #68. jsdom has no canvas, so Cytoscape is stubbed and what is asserted is everything
// the page owes a reader *besides* the picture: which corpus this is and over what
// window, that the bound is stated rather than hidden, the kinds in a legend, and the
// same graph in words underneath. That is not a workaround — those are the readings a
// keyboard and a screen reader get, and the picture is the one part of the page that
// carries nothing they cannot reach.
//
// `on` is captured rather than ignored: the tap handler the stub is handed is the canvas's
// only behaviour, and calling it is the only way to check where a node opens (#69). The
// collection is a chainable recorder, so the name search's canvas half (chapter 05 item 4)
// is checkable too: what the search asked the canvas to emphasize is in its calls.
const destroy = vi.fn();
const on = vi.fn();
const zoom = vi.fn(() => 1);
const fit = vi.fn();
const center = vi.fn();
const collection = {
  addClass: vi.fn((): typeof collection => collection),
  removeClass: vi.fn((): typeof collection => collection),
  connectedEdges: vi.fn((): typeof collection => collection),
  nonempty: vi.fn(() => true),
};
const nodes = vi.fn(() => collection);
const edges = vi.fn(() => collection);
const getElementById = vi.fn(() => collection);
vi.mock("cytoscape", () => ({
  default: Object.assign(vi.fn(() => ({ destroy, on, zoom, fit, center, nodes, edges, getElementById })), {
    use: vi.fn(),
  }),
}));

const node = (id: string, canonicalName: string, kind: GraphView["nodes"][number]["kind"], articleCount: number) => ({
  id,
  canonicalName,
  kind,
  articleCount,
});

// A graph drawn from a wider working set than it shows, so the page has a bound to state:
// three of five names, one of each kind.
const view: GraphView = {
  retainedDays: 7,
  promotionFloor: 5,
  entityCount: 5,
  articleCount: 24,
  from: "2026-08-26T06:00:00Z",
  to: "2026-09-01T18:00:00Z",
  nodes: [
    node("e1", "Reserve Bank", "organization", 18),
    node("e2", "Ada Lovelace", "person", 11),
    node("e3", "Canberra", "location", 6),
  ],
  edges: [
    { entityAId: "e1", entityBId: "e2", weight: 9 },
    { entityAId: "e1", entityBId: "e3", weight: 4 },
  ],
};

function render(overrides: Partial<GraphView> = {}) {
  vi.mocked(fetch).mockResolvedValue(jsonResponse({ ...view, ...overrides }));
  return renderWithProviders(<Graph />, { route: "/graph" });
}

// Cytoscape is loaded inside the plot's effect (graphRegister.tsx), so the canvas exists a moment after the
// picture's frame does. The reference drew it synchronously; the handlers below are only registered once it has.
async function canvasDrawn() {
  await screen.findByRole("img");
  await waitFor(() => expect(on).toHaveBeenCalled());
}

describe("Knowledge graph — UI states", () => {
  it("offers a page reload when the canvas fails and keeps the reporting readable", async () => {
    vi.mocked(cytoscape).mockImplementationOnce(() => { throw new Error("canvas unavailable"); });
    const reload = vi.fn();
    vi.stubGlobal("location", { pathname: "/graph", reload });
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      render();
      expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the graph canvas");
      expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Zoom in" })).toBeDisabled();
      await userEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(reload).toHaveBeenCalledOnce();
    } finally {
      log.mockRestore();
    }
  });

  it("says it is reading the graph while the request is in flight", () => {
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<Graph />, { route: "/graph" });

    expect(screen.getByRole("status")).toHaveTextContent("Reading the graph");
  });

  it("offers a retry when the request fails, and does not call it an empty graph", async () => {
    vi.mocked(fetch)
      .mockRejectedValueOnce(new Error("server unavailable"))
      .mockResolvedValueOnce(jsonResponse(view));

    renderWithProviders(<Graph />, { route: "/graph" });

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the knowledge graph");
    expect(screen.queryByText(/No name has been resolved/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
  });

  it("states a graph nothing has been resolved into as the rule that would fill it", async () => {
    render({ nodes: [], edges: [], entityCount: 0, articleCount: 0, from: null, to: null });

    expect(await screen.findByText(/No name has been resolved into the graph yet/)).toBeInTheDocument();
    // An empty graph is not a failure and says so by not being one.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(/5 separate reports/)).toBeInTheDocument();
    expect(screen.getByText(/last 7 days/)).toBeInTheDocument();
  });

  // The second empty graph, and the one the promotion floor does not explain: names cleared
  // the floor, nothing co-cited them, and the view draws no isolate. Telling this reader
  // "no name has been resolved" would state the opposite of what they are looking at.
  it("distinguishes a graph with names but no links from one with no names at all", async () => {
    render({ nodes: [], edges: [], entityCount: 5, articleCount: 0, from: null, to: null });

    expect(await screen.findByText(/5 names have been resolved/)).toBeInTheDocument();
    expect(screen.getByText(/no two names have yet been reported together/)).toBeInTheDocument();
    expect(screen.queryByText(/No name has been resolved/)).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("Knowledge graph — the corpus it reads", () => {
  it("states which corpus and which window before it draws anything", async () => {
    render();

    // The distinction the whole page turns on: this is not the curated corpus the rest
    // of Tessera reads.
    expect(await screen.findByText(/retained firehose/)).toBeInTheDocument();
    expect(screen.getByText(/wider and rougher body of reporting than the Stories/)).toBeInTheDocument();

    // Scoped to the ledger: "Reporting" is a term in every register row too, which is the
    // point — the same fact is stated per name below and over the whole graph up here.
    const ledger = within(screen.getByText("Corpus").closest("dl")!);
    expect(ledger.getByText("Corpus").closest("div")).toHaveTextContent("GDELT firehose");
    expect(ledger.getByText("Retention window").closest("div")).toHaveTextContent(
      "Rolling 7 days of firehose metadata",
    );
    expect(ledger.getByText("Reporting").closest("div")).toHaveTextContent("24 reports cited");
  });

  // Retention expires `metadata_only` GDELT rows and nothing else (CONTEXT.md, Retention
  // Window), so the Curated Corpus and anything a Story or a Brief holds can be cited from
  // outside the rolling window. The rule and the span are separate rows for that reason, and
  // the span the page states is the one the endpoint measured. Asserted on `dateTime` rather
  // than the rendered text, which is `toLocaleDateString` and so belongs to the runtime.
  it("states the retention rule apart from the span of reporting it actually cites", async () => {
    render({ from: "2026-07-02T06:00:00Z", to: "2026-09-01T18:00:00Z" });

    const ledger = within((await screen.findByText("Corpus")).closest("dl")!);
    const retention = ledger.getByText("Retention window").closest("div")!;
    const reporting = ledger.getByText("Reporting").closest("div")!;

    // A 61-day span under a 7-day rule: the rule must not be stamped across it.
    expect([...reporting.querySelectorAll("time")].map((el) => el.getAttribute("dateTime"))).toEqual([
      "2026-07-02T06:00:00Z",
      "2026-09-01T18:00:00Z",
    ]);
    expect(reporting).toHaveTextContent("24 reports cited");
    expect(retention).toHaveTextContent("Rolling 7 days of firehose metadata");
    expect(retention.querySelector("time")).toBeNull();
  });

  it("states the bound it drew under rather than implying the graph is three names wide", async () => {
    render();

    expect(await screen.findByText("Drawn")).toBeInTheDocument();
    expect(screen.getByText("Drawn").closest("div")).toHaveTextContent("3 of 5 names");
    // The bound, as a count in the ledger rather than a sentence in the prose
    // (chapter 05 item 5), beside the rule that governs what is a name at all.
    expect(screen.getByText("Kept").closest("div")).toHaveTextContent(
      "the 3 most reported names, and each one's strongest links",
    );
    expect(screen.getByText("Names enter at").closest("div")).toHaveTextContent("5 separate reports");
  });

  it("claims no bound when it drew the whole working set", async () => {
    render({ entityCount: 3 });

    expect(await screen.findByText("Drawn")).toBeInTheDocument();
    expect(screen.getByText("Drawn").closest("div")).toHaveTextContent("All 3 names");
    expect(screen.queryByText(/most reported names/)).not.toBeInTheDocument();
  });
});

describe("Knowledge graph — the picture and its reading in words", () => {
  it("names every kind it drew, and only the kinds it drew", async () => {
    render();

    const key = await screen.findByRole("list", { name: "What each shape in the graph is" });
    expect(within(key).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "person · 1",
      "organization · 1",
      "location · 1",
    ]);
  });

  it("draws the graph as a labelled picture, with what it draws stated in words", async () => {
    render();

    const plot = await screen.findByRole("img");
    expect(plot).toHaveAccessibleName(
      "A graph of 3 names joined by 2 co-mention links, grouped so names reported together sit beside each other. Every name it draws is listed in words beside it, and opens that name's own neighbourhood.",
    );
  });

  it("registers every drawn name with its kind, its reporting and its links, each opening its own neighbourhood", async () => {
    render();

    const register = await screen.findByRole("region", { name: "Names in the graph" });
    const rows = within(register).getAllByRole("listitem");
    // Most reported first, which is the order the view ranked them in. Each name is the link
    // out to that name's neighbourhood (#69) — the reachability a canvas tap cannot give a
    // keyboard or a screen reader.
    expect(rows.map((row) => row.querySelector(".entry-title")?.textContent)).toEqual([
      "Reserve Bank",
      "Ada Lovelace",
      "Canberra",
    ]);
    expect(within(register).getByRole("link", { name: "Ada Lovelace" })).toHaveAttribute(
      "href",
      "/graph/entities/e2",
    );
    // The two quantities the picture encodes as node size and line width, in words:
    // nothing on this page is stated by the drawing alone.
    expect(rows[0]).toHaveTextContent("18 reports");
    expect(rows[0]).toHaveTextContent("organization");
    expect(rows[0]).toHaveTextContent("Links drawn2");
    expect(rows[0]).toHaveTextContent("Strongest linkAda Lovelace · 9 reports");
    expect(rows[2]).toHaveTextContent("Links drawn1");
    expect(rows[2]).toHaveTextContent("Strongest linkReserve Bank · 4 reports");
  });

  it("states a zero for a name whose every tie was to a name outside the bound, and no strongest link", async () => {
    render({ edges: [] });

    const register = await screen.findByRole("region", { name: "Names in the graph" });
    expect(within(register).getAllByRole("listitem")[0]).toHaveTextContent("Links drawn0");
    expect(screen.queryByText("Strongest link")).not.toBeInTheDocument();
  });

  // The first acceptance criterion of #69, on the surface it is reached from: tapping a name
  // opens that name's neighbourhood. Cytoscape is stubbed, so the handler it was handed is
  // called directly — there is no canvas in jsdom to click, and the handler is the whole of
  // the behaviour.
  it("opens a name's own neighbourhood when its node is tapped", async () => {
    render();
    await canvasDrawn();

    // Selected by the selector it was registered for: the plot also wires a handler for a
    // tapped *line*, which this page hands it nothing to do (#69 does).
    const [, , handler] = on.mock.calls.filter(([event, selector]) => event === "tap" && selector === "node").at(-1) as [
      string,
      string,
      (e: unknown) => void,
    ];
    act(() => handler({ target: { id: () => "e2" } }));

    await waitFor(() => expect(nav.pathname).toBe("/graph/entities/e2"));
  });

  it("opens an edge's evidence in the matching neighbourhood", async () => {
    render();
    await canvasDrawn();

    const [, , handler] = on.mock.calls.filter(([event, selector]) => event === "tap" && selector === "edge").at(-1) as [
      string,
      string,
      (e: unknown) => void,
    ];
    act(() => handler({ target: { data: () => ({ source: "e1", target: "e2" }) } }));

    await waitFor(() => expect(`${nav.pathname}?${nav.search}`).toBe("/graph/entities/e1?link=e2"));
  });

  it("offers labelled viewport controls", async () => {
    render();

    expect(await screen.findByRole("group", { name: "Graph controls" })).toBeInTheDocument();
    await canvasDrawn();
    const controls = screen.getByRole("group", { name: "Graph controls" });
    expect(within(controls).getByRole("button", { name: "Zoom in" })).toHaveAttribute("title", "Zoom in");
    expect(within(controls).getByRole("button", { name: "Zoom out" })).toHaveAttribute("title", "Zoom out");
    expect(within(controls).getByRole("button", { name: "Fit graph" })).toHaveAttribute("title", "Fit graph");

    await userEvent.click(within(controls).getByRole("button", { name: "Zoom in" }));
    await userEvent.click(within(controls).getByRole("button", { name: "Zoom out" }));
    await userEvent.click(within(controls).getByRole("button", { name: "Fit graph" }));
    expect(zoom).toHaveBeenCalledWith(1.2);
    expect(zoom).toHaveBeenCalledWith(0.8);
    expect(fit).toHaveBeenCalledWith(undefined, 28);
  });
});

// Chapter 05 item 4's own checks: the rail's search highlights its matches on the canvas —
// dim the rest, keep them drawn — and a row's Locate moves the viewport to the name it
// names. The canvas is the stub, so the classes it was asked to wear are the assertion.
describe("Knowledge graph — the name search", () => {
  it("narrows the names by a partial match and highlights that match on the canvas", async () => {
    render();

    await screen.findByRole("region", { name: "Names in the graph" });
    await canvasDrawn();
    getElementById.mockClear();
    collection.addClass.mockClear();

    await userEvent.type(screen.getByLabelText("Search"), "ada");

    const register = screen.getByRole("region", { name: "Names in the graph" });
    expect(within(register).getAllByRole("listitem")).toHaveLength(1);
    expect(within(register).getByRole("link", { name: "Ada Lovelace" })).toBeInTheDocument();
    expect(getElementById).toHaveBeenCalledWith("e2");
    expect(collection.addClass).toHaveBeenCalledWith("graph-searched");
    // The rest are dimmed rather than removed: removing the non-matching names would
    // destroy the neighbourhood context that makes a match mean anything.
    expect(collection.addClass).toHaveBeenCalledWith("graph-searched-off");

    // And clearing the box clears the canvas with it.
    await userEvent.clear(screen.getByLabelText("Search"));
    expect(collection.removeClass).toHaveBeenCalledWith("graph-searched graph-searched-off");
  });

  it("says so when no name matches what was typed, and keeps the picture drawn", async () => {
    render();

    await userEvent.type(await screen.findByLabelText("Search"), "zeppelin");

    const register = screen.getByRole("region", { name: "Names in the graph" });
    expect(register).toHaveTextContent(/No name matches/);
    expect(screen.getByRole("img")).toBeInTheDocument();
  });

  it("moves the viewport to a name whose row asked for it", async () => {
    render();

    const register = await screen.findByRole("region", { name: "Names in the graph" });
    await canvasDrawn();
    getElementById.mockClear();
    await userEvent.click(within(register).getAllByRole("button", { name: "Locate on the canvas" })[0]);

    expect(getElementById).toHaveBeenCalledWith("e1");
    expect(zoom).toHaveBeenCalledWith(1.3);
    expect(center).toHaveBeenCalledWith(collection);
  });
});

// Chapter 05 item 4: the rail's name list is bounded like every long list, through the
// shared paging control, client-side over the names the payload already holds.
describe("Knowledge graph — the rail's name list pages", () => {
  it("shows a page of names at a time and steps through them", async () => {
    const many = Array.from({ length: 25 }, (_, i) =>
      node(`e${i + 1}`, `Name number ${i + 1}`, "person", 100 - i),
    );
    render({ nodes: many, edges: [], entityCount: 25, articleCount: 40 });

    const register = await screen.findByRole("region", { name: "Names in the graph" });
    expect(within(register).getAllByRole("listitem")).toHaveLength(20);
    expect(screen.getByText(/Entries 1–20 of 25/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next" }));

    expect(within(register).getAllByRole("listitem")).toHaveLength(5);
    expect(screen.getByText(/Entries 21–25 of 25/)).toBeInTheDocument();

    // And typing starts the list over on its first page, wherever it was — and a match
    // set that fits one page draws no paging control at all.
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await userEvent.type(screen.getByLabelText("Search"), "number 1");
    // 1 and 10 through 19.
    expect(within(register).getAllByRole("listitem")).toHaveLength(11);
    expect(screen.queryByText(/Entries/)).not.toBeInTheDocument();
  });
});
