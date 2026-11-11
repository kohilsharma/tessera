"use client";

// Ported from frontend/src/components/graphRegister.tsx (S01-12). Unchanged except for how Cytoscape is loaded:
// the reference imports it at module level, which would run `window`-dependent code while Next builds and
// server-renders this module. Here `cytoscape` and `cytoscape-fcose` are imported inside the plot's effect, so the
// server renders the empty frame and the browser draws into it; nothing else in this file touches a browser global
// before an effect runs.
import { useEffect, useRef, useState, type ReactNode } from "react";
import type cytoscape from "cytoscape";
import type { Css, ElementDefinition, StylesheetJson } from "cytoscape";
import { ArrowsOut, MagnifyingGlassMinus, MagnifyingGlassPlus } from "@phosphor-icons/react";
import { ENTITY_KINDS, ENTITY_KIND_LABELS, type EntityKind, type GraphEdge, type GraphNode } from "@/api/client";
import { peakOf } from "./scale";
import { RetryableError } from "./uiStates";

// The plugin registration is once per page load, as the reference's module-level one is: fcose is the layout both
// graph surfaces draw (chapter 05 item 3), and registering it per plot would be the same registration made twice.
let fcoseRegistered = false;
async function loadCytoscape(): Promise<typeof cytoscape> {
  const [{ default: core }, { default: fcose }] = await Promise.all([import("cytoscape"), import("cytoscape-fcose")]);
  if (!fcoseRegistered) {
    core.use(fcose);
    fcoseRegistered = true;
  }
  return core;
}

// The graph drawn the same way wherever it is drawn — the bounded global view (#68) and one
// Entity's neighbourhood (#69). Shared for the reason the two share a read path server-side:
// a name that is an ellipse on one page and a square on the other would be two claims about
// one graph. What differs between the pages is the words around the picture, which is each
// page's own business, and which name is at the centre, which is a parameter here.

// Kind carried three ways at once (DESIGN.md's Redundant Signal Rule): ink, shape, and the
// word itself in the legend and in every register row — so the graph reads in greyscale, and
// to anyone who cannot tell #1458a6 from #492e84.
//
// The inks are read from the contract tokens at draw time so the canvas cannot drift from the
// legend beside it, which takes the same tokens through CSS. No hex here: DESIGN.md keeps the
// palette at `:root` and has pages consume it, and a fallback copy would be a second palette
// to keep in step — jsdom resolves no custom properties, but jsdom also renders no canvas, so
// nothing there ever observes the value.
const KIND_MARK: Record<EntityKind, { shape: Css.NodeShape; token: string }> = {
  person: { shape: "ellipse", token: "--left" },
  organization: { shape: "rectangle", token: "--diverge" },
  location: { shape: "diamond", token: "--imply" },
};

function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Both payloads structurally: a picture is nodes and edges, and neither page's extra facts
// are the layout's business.
export type GraphPicture = { nodes: GraphNode[]; edges: GraphEdge[] };

// "1 report" / "24 reports", wherever a count of reporting is stated — over a whole graph, on
// one name, or on one link — so every one of them reads as the same unit.
export const reports = (count: number) => `${count} report${count === 1 ? "" : "s"}`;

// The rail's find-a-name box, narrowed the same way on both pages that hold one. Client-side
// over the drawn names, because the endpoint takes no parameters and the bound is its decision
// (ADR-0028's bounded read seam) — narrowing what is *listed* is not narrowing what is *drawn*.
export const namesMatching = (nodes: GraphNode[], query: string) => {
  const needle = query.trim().toLowerCase();
  return nodes.filter((node) => node.canonicalName.toLowerCase().includes(needle));
};

// The name search's page-side state, shared by both graph surfaces because it is one feature
// (chapter 05 item 4): the query, the matches it narrows to, the ids the canvas highlights,
// and the one name the viewport was last asked to move to. Clearing the box clears the
// viewport with it — the highlight and the pan are the search's, and neither outlives it.
export function useGraphNameSearch(nodes: GraphNode[]) {
  const [nameQuery, setNameQuery] = useState("");
  const [revealId, setRevealId] = useState<string | null>(null);
  useEffect(() => {
    setRevealId(null);
  }, [nameQuery]);
  const shown = namesMatching(nodes, nameQuery);
  const matchIds = nameQuery.trim() ? shown.map((node) => node.id) : null;
  return { nameQuery, setNameQuery, shown, matchIds, revealId, setRevealId };
}

// The corpus every graph surface reads, and the rule that bounds half of it, in one wording
// for both. AGENTS.md's membership invariant exempts this seam on the condition that it states
// its corpus on screen — so the statement is shared with the picture rather than written per
// page, and a surface that draws the graph cannot forget to make it.
//
// Two rows, not one value: CONTEXT.md's *Retention Window* expires only `metadata_only` GDELT
// rows, so the Curated Corpus, anything enriched with text, and any Article a Story or Brief
// holds all outlive it. "Rolling 7 days" is true of the firehose and false of the graph, which
// is why the measured span each page holds rides separately.
export function corpusLedger(retainedDays: number): { term: string; value: ReactNode }[] {
  return [
    { term: "Corpus", value: "GDELT firehose, plus Tessera’s Curated Corpus" },
    { term: "Retention window", value: `Rolling ${retainedDays} days of firehose metadata` },
  ];
}

// The ledger drawn, for the surfaces that draw one as a list rather than as a Record
// masthead's. `rows` is each page's own — a global view states its span and how much of
// the graph is on screen, a review queue states neither — and the corpus rows come first,
// because which corpus was read is the fact the others are true *of*.
export function GraphLedger({ retainedDays, rows = [] }: { retainedDays: number; rows?: { term: string; value: ReactNode }[] }) {
  return (
    <dl className="graph-ledger">
      {[...corpusLedger(retainedDays), ...rows].map(({ term, value }) => (
        <div key={term}>
          <dt>{term}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

// "All 34 names" / "20 of 34 names" / "No names" — how much of a working set is drawn,
// stated the same way wherever a picture is bounded. Read from the drawn nodes against the
// count the endpoint measured, so it never implies the graph is as wide as the screen.
export function drawnOf(shown: number, whole: number): string {
  if (whole === 0) return "No names";
  return shown === whole ? `All ${whole} names` : `${shown} of ${whole} names`;
}

// The other end of a line from one name. Stored order is storage's business — a pair is one
// row ordered by id — so no reader surface should be re-deriving which end it arrived from.
export function otherEnd(edge: GraphEdge, entityId: string): string {
  return edge.entityAId === entityId ? edge.entityBId : edge.entityAId;
}

// Every drawn line each drawn name is on. What both surfaces read an edge list for: degree,
// the strongest tie, the weight of one pair, the interlinks a neighbour carries. Read from the
// edges in view rather than from a count the endpoint could send, so what it measures is the
// picture on screen — and walked once here rather than in a loop per page, because handling
// both ends of every row is the part that is easy to get wrong twice.
export function edgesOn(edges: GraphEdge[]): Map<string, GraphEdge[]> {
  const on = new Map<string, GraphEdge[]>();
  for (const edge of edges) {
    for (const end of [edge.entityAId, edge.entityBId]) {
      const held = on.get(end);
      if (held) held.push(edge);
      else on.set(end, [edge]);
    }
  }
  return on;
}

// The heaviest of the lines one name is on, first-wins on a tie so the payload's own order
// (weight descending) decides. `undefined` where the name is on none, which is a name the
// picture draws as an isolate and a register row states as `Links drawn 0`.
export function strongestOf(edges: GraphEdge[]): GraphEdge | undefined {
  return edges.reduce<GraphEdge | undefined>((best, edge) => (best && best.weight >= edge.weight ? best : edge), undefined);
}

// Chapter 05 item 3: which names belong together. Kind already drives shape and ink, so
// grouping by kind would only restate what the shape says; the grouping that adds
// information is *community* — names that co-occur end up beside each other, and a
// community reads as one story's cast. Label propagation over the weighted edge list:
// every name starts in a community of itself, then repeatedly adopts the community its
// heaviest ties already belong to, until nobody moves. Cytoscape 3.33.1 ships no
// `markovClustering` (checked), so this is the plain-JS route the plan named — a dozen
// lines over an edge list this size, deterministic because ties break on the lexically
// smallest label and the walk follows the payload's own node order.
//
// Exported and pure, like toGraphElements beside it: the grouping the picture rests on
// is checkable without a canvas, which is the only place anything about the picture is
// checkable.
export function communitiesOf(nodes: GraphNode[], edges: GraphEdge[]): Map<string, string> {
  const neighbours = new Map<string, { id: string; weight: number }[]>();
  for (const edge of edges) {
    for (const [end, other] of [
      [edge.entityAId, edge.entityBId],
      [edge.entityBId, edge.entityAId],
    ] as const) {
      const held = neighbours.get(end);
      if (held) held.push({ id: other, weight: edge.weight });
      else neighbours.set(end, [{ id: other, weight: edge.weight }]);
    }
  }

  let labels = new Map(nodes.map((node) => [node.id, node.id]));
  // Label propagation can oscillate on a tie, so the walk is bounded rather than run to
  // a fixed point that may never arrive; ten rounds is far past where a 50-name graph
  // settles, and the labels it holds then are a grouping, not a proof.
  for (let round = 0; round < 10; round++) {
    const next = new Map(labels);
    let moved = false;
    for (const node of nodes) {
      const weights = new Map<string, number>();
      for (const { id, weight } of neighbours.get(node.id) ?? []) {
        // Asynchronous — reading the labels this round has already moved, not last
        // round's — because the synchronous form oscillates forever on an odd cycle,
        // which a triangle of names is.
        const label = next.get(id);
        if (label !== undefined) weights.set(label, (weights.get(label) ?? 0) + weight);
      }
      if (weights.size === 0) continue;
      // Best weight wins; a tie goes to the lexically smallest label so the same edge list
      // always groups the same way. `best` starts at "" only so the loop has something to
      // compare against — every real weight is at least 1, so it can never survive.
      let best = "";
      let bestWeight = -1;
      for (const [label, weight] of weights) {
        if (weight > bestWeight || (weight === bestWeight && label < best)) {
          best = label;
          bestWeight = weight;
        }
      }
      if (best !== next.get(node.id)) {
        next.set(node.id, best);
        moved = true;
      }
    }
    labels = next;
    if (!moved) break;
  }
  return labels;
}

// The graph as Cytoscape wants it. Exported and pure so the mapping the picture rests on is
// checkable without a canvas: jsdom cannot render one, so the renderer is stubbed in the
// tests and this is what those tests can still hold to account.
//
// `share` is each quantity against the largest of its kind on the page, so node size reads as
// reporting and edge width as co-mention weight. Both are stated in words in the register
// below — the picture is never the only place a number appears.
//
// `parent` is the community a name sits in (chapter 05 item 3): each community of two or
// more becomes a compound parent node, laid out by fcose as one group, so a story's cast
// occupies one place on the canvas. A community of one draws no wrapper — a box around a
// lone name states a grouping the graph does not support. Kind keeps its shape and ink
// inside the community; the community is the *position*, never a second colour channel.
//
// `focusId` marks the one name a neighbourhood is drawn around, and is absent on the global
// view, where no name is the subject. Set only on the matched node, so what the global view
// hands the layout is unchanged by #69 existing.
export function toGraphElements(view: GraphPicture, focusId?: string): ElementDefinition[] {
  const busiest = peakOf(view.nodes.map((node) => node.articleCount));
  const heaviest = peakOf(view.edges.map((edge) => edge.weight));

  const labels = communitiesOf(view.nodes, view.edges);
  const members = new Map<string, string[]>();
  for (const node of view.nodes) {
    const label = labels.get(node.id) ?? node.id;
    const held = members.get(label);
    if (held) held.push(node.id);
    else members.set(label, [node.id]);
  }
  // The community's own name is the label it settled on — some node's id — prefixed so it
  // can never collide with a real id.
  const parentOf = new Map<string, string>();
  for (const [label, ids] of members) {
    if (ids.length < 2) continue;
    for (const id of ids) parentOf.set(id, `community:${label}`);
  }

  return [
    ...[...new Set(parentOf.values())].map((id) => ({ data: { id } })),
    ...view.nodes.map((node) => ({
      data: {
        id: node.id,
        name: node.canonicalName,
        kind: node.kind,
        share: node.articleCount / busiest,
        ...(parentOf.get(node.id) ? { parent: parentOf.get(node.id) } : {}),
        ...(node.id === focusId ? { focus: true } : {}),
      },
    })),
    ...view.edges.map((edge) => ({
      data: {
        id: `${edge.entityAId}~${edge.entityBId}`,
        source: edge.entityAId,
        target: edge.entityBId,
        share: edge.weight / heaviest,
      },
    })),
  ];
}

// The graph uses shape, ink and labels together so kind remains readable without colour.
//
// The focus is marked by border weight and type size rather than by ink, so it survives
// greyscale — and it is never the only statement of which name this is: the page's masthead
// carries that name in words.
function stylesheet(): StylesheetJson {
  return [
    {
      selector: "node",
      style: {
        label: "data(name)",
        width: "mapData(share, 0, 1, 16, 44)",
        height: "mapData(share, 0, 1, 16, 44)",
        "border-width": 1,
        "border-color": token("--ink"),
        "font-family": token("--font-ui"),
        "font-size": 11,
        "font-weight": 700,
        color: token("--ink"),
        "text-valign": "bottom",
        "text-margin-y": 4,
        "text-background-color": token("--paper"),
        "text-background-opacity": 0.85,
        "text-background-padding": "2px",
        // The zoom threshold: below it a label would render smaller than this and is
        // dropped instead of overlapping its neighbours into illegibility.
        "min-zoomed-font-size": 8,
      },
    },
    // A community's compound parent (chapter 05 item 3): a wash and a rule around one
    // story's cast, nothing more. No ink and no label — kind keeps the colour channel,
    // the community only owns position, and an unnamed region reads as ground rather
    // than as a thing that wants reading.
    {
      selector: "node:parent",
      style: {
        shape: "round-rectangle",
        width: 10,
        height: 10,
        "border-width": 1,
        "border-color": token("--rule2"),
        "background-color": token("--paper2"),
        "background-opacity": 0.55,
        label: "",
      },
    },
    ...ENTITY_KINDS.map((kind) => ({
      selector: `node[kind="${kind}"]`,
      style: { shape: KIND_MARK[kind].shape, "background-color": token(KIND_MARK[kind].token) },
    })),
    {
      selector: "node[focus]",
      style: { "border-width": 3, "font-size": 12, "text-background-opacity": 1 },
    },
    {
      selector: "edge",
      style: {
        width: "mapData(share, 0, 1, 1, 5)",
        "line-color": token("--quiet"),
        opacity: 0.55,
        "curve-style": "straight",
      },
    },
    {
      selector: ".graph-dimmed",
      style: { opacity: 0.16 },
    },
    {
      selector: "node.graph-neighbor",
      style: { opacity: 0.9 },
    },
    {
      selector: "node.graph-hovered",
      style: { "border-width": 3, "text-background-opacity": 1 },
    },
    {
      selector: "edge.graph-hovered",
      style: { width: "mapData(share, 0, 1, 2, 7)", opacity: 1 },
    },
    // The name search's two states (chapter 05 item 4): a match is emphasized the way a
    // hover is, and everything else is dimmed rather than removed — removing the
    // non-matching nodes would destroy the neighbourhood context that makes a match
    // mean anything.
    {
      selector: "node.graph-searched",
      style: { "border-width": 3, "font-size": 12, "text-background-opacity": 1 },
    },
    {
      selector: ".graph-searched-off",
      style: { opacity: 0.16 },
    },
  ];
}

// The picture. A reader pans and zooms it, hovering explains the relationship in front of them,
// and tapping a name opens that name's neighbourhood
// (#69) — the same destination the register row beneath it links to, because a canvas is
// unreachable by keyboard and unreadable by a screen reader — and, where the page has
// somewhere to put it, tapping a line opens the reporting that line was drawn from.
// `role="img"` with a label that states what it draws, and the register under it is the same
// graph in words, which is the reading those two get.
//
// `matchIds` and `revealId` are the name search's halves (chapter 05 item 4): the ids that
// match what was typed, highlighted on the canvas while the rest dims, and the one name a
// reader picked out of the rail's list, which the viewport moves to. Both are the page's —
// the canvas only draws what it is told, the same division as `focusId`.
//
// Nothing here edits the graph, so nothing is grabbable or selectable: `onOpen` navigates, it
// does not select, and a selected node would draw a state the page does not otherwise have.
export function GraphPlot({
  view,
  focusId,
  label,
  matchIds,
  revealId,
  onOpen,
  onOpenEdge,
}: {
  view: GraphPicture;
  focusId?: string;
  label: string;
  matchIds?: readonly string[] | null;
  revealId?: string | null;
  onOpen: (entityId: string) => void;
  // The two names a tapped line joins, in stored order. Absent on the global view, which has
  // no drawer to open one into; a page that takes it decides which of its lines it can answer
  // for. Reading it back off the element's own data keeps the handler out of the layout's way.
  onOpenEdge?: (entityAId: string, entityBId: string) => void;
}) {
  const plot = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);
  // Bumped each time a canvas has been drawn: Cytoscape arrives after the first render, and the search and reveal
  // effects below act on a canvas that exists, so they re-run when one does.
  const [drawn, setDrawn] = useState(0);
  const [failed, setFailed] = useState(false);
  const [tooltip, setTooltip] = useState<{ text: string; x: number; y: number } | null>(null);
  // The latest handlers, read at tap time: in the dependency list they would tear down and
  // re-run the force layout on every render that redefines a callback, and a graph that
  // re-settles while it is being read is a graph being read twice.
  const open = useRef(onOpen);
  open.current = onOpen;
  const openEdge = useRef(onOpenEdge);
  openEdge.current = onOpenEdge;
  // Identity-free, so a parent's re-render with a fresh array of the same ids is not a new
  // search — only the ids themselves are.
  const matchKey = matchIds?.join("\n") ?? null;
  useEffect(() => {
    if (!plot.current) return;
    const container = plot.current;
    let cancelled = false;
    let cy: cytoscape.Core | null = null;
    setFailed(false);
    void loadCytoscape().then((cytoscape) => {
      if (cancelled) return;
      cy = cytoscape({
        container,
        elements: toGraphElements(view, focusId),
        style: stylesheet(),
        // fcose is the layout that understands compound parents (chapter 05 item 3): each
        // community is laid out as one group and the communities placed among themselves,
        // which `cose` cannot do. Retuned for a 50-name graph — repulsion raised to 16000
        // from the cose setting's 12000, ideal edge length to 110 from 90, node separation
        // 90, and `proof` quality for the iterations a grouped layout needs; the old values
        // were tuned for a denser hairball. The settle is the vocabulary's `enter`
        // (DESIGN.md §7): one arrival at its duration, the relationships moving into the
        // places computed for them; reduced motion keeps the same final arrangement
        // without the movement. Cast because the option names are the plugin's, which the
        // core's LayoutOptions union does not know.
        layout: {
          name: "fcose",
          quality: "proof",
          animate: !(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false),
          animationDuration: 320,
          padding: 28,
          nodeRepulsion: 16000,
          idealEdgeLength: 110,
          nodeSeparation: 90,
        } as cytoscape.LayoutOptions,
        autoungrabify: true,
        autounselectify: true,
      });
      graph.current = cy;
      const nodeById = new Map(view.nodes.map((node) => [node.id, node]));
      const edgeById = new Map(view.edges.map((edge) => [`${edge.entityAId}~${edge.entityBId}`, edge]));
      cy.on("tap", "node", (event) => open.current(event.target.id()));
      cy.on("tap", "edge", (event) => {
        const { source, target } = event.target.data() as { source: string; target: string };
        openEdge.current?.(source, target);
      });

      const canvas = cy;
      const clearHover = () => {
        canvas.elements().removeClass("graph-hovered graph-neighbor graph-dimmed");
        setTooltip(null);
      };
      const showTooltip = (event: cytoscape.EventObject, text: string) => {
        const position = event.renderedPosition ?? event.position ?? { x: 0, y: 0 };
        // Cytoscape reports coordinates inside the plot, while the tooltip is positioned
        // against the frame. Include the plot's 18px top margin before the cursor gap.
        setTooltip({ text, x: position.x + 12, y: position.y + 30 });
      };
      cy.on("mouseover", "node", (event) => {
        const target = event.target;
        canvas.elements().addClass("graph-dimmed");
        target.removeClass("graph-dimmed").addClass("graph-hovered");
        target.neighborhood().removeClass("graph-dimmed").addClass("graph-neighbor");
        const data = target.data() as { id: string };
        const node = nodeById.get(data.id);
        if (node) showTooltip(event, `${ENTITY_KIND_LABELS[node.kind]} entity: ${node.canonicalName} · ${reports(node.articleCount)}`);
      });
      cy.on("mouseover", "edge", (event) => {
        const target = event.target;
        canvas.elements().addClass("graph-dimmed");
        target.removeClass("graph-dimmed").addClass("graph-hovered");
        target.connectedNodes().removeClass("graph-dimmed").addClass("graph-neighbor");
        const data = target.data() as { id: string; source: string; target: string };
        const edge = edgeById.get(data.id);
        if (edge) {
          const source = nodeById.get(data.source)?.canonicalName ?? data.source;
          const targetName = nodeById.get(data.target)?.canonicalName ?? data.target;
          showTooltip(event, `Co-mention link: ${source} + ${targetName} · ${reports(edge.weight)}`);
        }
      });
      cy.on("mouseout", "node, edge", clearHover);
      setDrawn((count) => count + 1);
    }).catch((error: unknown) => {
      if (cancelled) return;
      cy?.destroy();
      cy = null;
      graph.current = null;
      setFailed(true);
      console.error("The graph canvas could not be loaded", error);
    });

    return () => {
      cancelled = true;
      graph.current = null;
      cy?.destroy();
      setTooltip(null);
    };
  }, [view, focusId]);

  // The search's canvas half: matches emphasized, everything else dimmed but drawn —
  // removing the non-matching names would destroy the neighbourhood context that makes
  // a match mean anything. Re-applied whenever the graph is re-laid out, because a new
  // canvas carries no classes: the search a reader typed must survive the picture being
  // redrawn under it.
  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.nodes().removeClass("graph-searched graph-searched-off");
    cy.edges().removeClass("graph-searched-off");
    if (!matchKey) return;
    cy.nodes().addClass("graph-searched-off");
    cy.edges().addClass("graph-searched-off");
    for (const id of matchIds ?? []) {
      cy.getElementById(id)
        .removeClass("graph-searched-off")
        .addClass("graph-searched")
        .connectedEdges()
        .removeClass("graph-searched-off");
    }
  }, [matchKey, view, focusId, drawn]); // eslint-disable-line react-hooks/exhaustive-deps

  // The search's way out of the list: the one name a reader picked, brought to the
  // middle of the viewport at a zoom where its label reads. Instant rather than
  // animated — the vocabulary has no motion for a viewport move, and inventing a
  // seventh is the thing DESIGN.md §7 exists to prevent.
  useEffect(() => {
    const cy = graph.current;
    if (!cy || !revealId) return;
    const node = cy.getElementById(revealId);
    if (!node.nonempty()) return;
    // A plain level zooms about the viewport's own centre, which is the point: the name
    // is then centred under it, so the two calls land the reader looking straight at it.
    cy.zoom(1.3);
    cy.center(node);
  }, [revealId, view, focusId, drawn]);

  return (
    <>
      {/* A failed module import is cached by the browser until a new document loads. */}
      {failed && <RetryableError message="Could not load the graph canvas." onRetry={() => window.location.reload()} retrying={false} />}
      <div className="graph-plot-frame">
        <div className="graph-plot" ref={plot} role="img" aria-label={label} />
        <div className="graph-controls" role="group" aria-label="Graph controls">
          <button type="button" aria-label="Zoom in" title="Zoom in" disabled={failed || drawn === 0} onClick={() => graph.current?.zoom(graph.current.zoom() + 0.2)}>
            <MagnifyingGlassPlus aria-hidden="true" size={20} />
          </button>
          <button type="button" aria-label="Zoom out" title="Zoom out" disabled={failed || drawn === 0} onClick={() => graph.current?.zoom(graph.current.zoom() - 0.2)}>
            <MagnifyingGlassMinus aria-hidden="true" size={20} />
          </button>
          <button type="button" aria-label="Fit graph" title="Fit graph" disabled={failed || drawn === 0} onClick={() => graph.current?.fit(undefined, 28)}>
            <ArrowsOut aria-hidden="true" size={20} />
          </button>
        </div>
        {tooltip && (
          <div className="graph-tooltip" role="tooltip" style={{ left: tooltip.x, top: tooltip.y }}>
            {tooltip.text}
          </div>
        )}
      </div>
    </>
  );
}

// Ink, shape and word for each kind, stated once for the whole picture — and only for the
// kinds actually on it: a legend of three marks where two are drawn states a distinction the
// picture does not make.
export function GraphKey({ nodes }: { nodes: GraphNode[] }) {
  const drawn = ENTITY_KINDS.map((kind) => ({
    kind,
    count: nodes.filter((node) => node.kind === kind).length,
  })).filter(({ count }) => count > 0);

  return (
    <ul className="graph-key" aria-label="What each shape in the graph is">
      {drawn.map(({ kind, count }) => (
        <li key={kind}>
          <span className={`graph-key-mark graph-key-mark--${kind}`} aria-hidden="true" />
          {ENTITY_KIND_LABELS[kind]} · {count}
        </li>
      ))}
    </ul>
  );
}
