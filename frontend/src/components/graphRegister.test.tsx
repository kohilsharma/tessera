import { describe, expect, it } from "vitest";
import { communitiesOf, toGraphElements } from "./graphRegister";
import type { GraphNode, GraphView } from "../api/client";

// The parts of the picture that are checkable without a canvas, and the parts a wrong answer
// would silently mis-draw: what Cytoscape is handed, and the grouping that decides where it
// goes. Shared by the global view (#68) and one Entity's neighbourhood (#69), so both are
// tested where they live rather than on either page.
const view: GraphView = {
  retainedDays: 7,
  promotionFloor: 5,
  entityCount: 5,
  articleCount: 24,
  from: "2026-08-26T06:00:00Z",
  to: "2026-09-01T18:00:00Z",
  nodes: [
    { id: "e1", canonicalName: "Reserve Bank", kind: "organization", articleCount: 18 },
    { id: "e2", canonicalName: "Ada Lovelace", kind: "person", articleCount: 11 },
    { id: "e3", canonicalName: "Canberra", kind: "location", articleCount: 6 },
  ],
  edges: [
    { entityAId: "e1", entityBId: "e2", weight: 9 },
    { entityAId: "e1", entityBId: "e3", weight: 4 },
  ],
};

describe("communities — names that co-occur end up together", () => {
  it("joins a connected set of names into one community", () => {
    const labels = communitiesOf(view.nodes, view.edges);

    expect(new Set(labels.values()).size).toBe(1);
  });

  // The point of grouping by community rather than kind: two casts that never shared a
  // report are two groups, and a name's group is where it sits on the canvas.
  it("keeps two sets of names that share no link apart", () => {
    const nodes: GraphNode[] = [
      ...view.nodes,
      { id: "e4", canonicalName: "Adafruit", kind: "organization", articleCount: 8 },
      { id: "e5", canonicalName: "Limor", kind: "person", articleCount: 5 },
    ];
    const labels = communitiesOf(nodes, [
      ...view.edges,
      { entityAId: "e4", entityBId: "e5", weight: 3 },
    ]);

    const groups = new Map<string, string[]>();
    for (const [id, label] of labels) {
      const held = groups.get(label);
      if (held) held.push(id);
      else groups.set(label, [id]);
    }
    expect(groups.size).toBe(2);
    expect(new Set(groups.get(labels.get("e1")!))).toEqual(new Set(["e1", "e2", "e3"]));
    expect(new Set(groups.get(labels.get("e4")!))).toEqual(new Set(["e4", "e5"]));
  });

  it("leaves a name on no link in a community of itself", () => {
    const labels = communitiesOf(view.nodes, []);

    expect(new Set(labels.values()).size).toBe(3);
  });

  // The same edge list must always group the same way: the canvas position of a name is
  // part of what the picture claims, so it cannot differ between two readings.
  it("is deterministic", () => {
    expect(communitiesOf(view.nodes, view.edges)).toEqual(communitiesOf(view.nodes, view.edges));
  });
});

describe("the elements handed to the layout", () => {
  const named = (elements: ReturnType<typeof toGraphElements>) =>
    elements.filter((element) => "name" in (element.data ?? {}));
  const parents = (elements: ReturnType<typeof toGraphElements>) =>
    elements.filter((element) => element.data !== undefined && !("name" in element.data) && !("source" in element.data));
  const edges = (elements: ReturnType<typeof toGraphElements>) =>
    elements.filter((element) => "source" in (element.data ?? {}));

  it("wraps each community of two or more in one compound parent, and only those", () => {
    const elements = toGraphElements(view);
    const parentIds = parents(elements).map((parent) => parent.data!.id);

    // One community over the whole connected fixture, so one parent — and no parent for
    // a name on its own (an empty-graph case, below) or a community of one.
    expect(parentIds).toHaveLength(1);
    expect(new Set(named(elements).map((node) => node.data!.parent))).toEqual(new Set(parentIds));
    expect(named(elements).map((node) => node.data!.id)).toEqual(["e1", "e2", "e3"]);
  });

  it("gives every node and edge its share of the largest quantity on the page", () => {
    const elements = toGraphElements(view);

    expect(named(elements)).toEqual([
      { data: { id: "e1", name: "Reserve Bank", kind: "organization", share: 1, parent: expect.any(String) } },
      { data: { id: "e2", name: "Ada Lovelace", kind: "person", share: 11 / 18, parent: expect.any(String) } },
      { data: { id: "e3", name: "Canberra", kind: "location", share: 6 / 18, parent: expect.any(String) } },
    ]);
    expect(edges(elements).map((edge) => edge.data)).toEqual([
      { id: "e1~e2", source: "e1", target: "e2", share: 1 },
      { id: "e1~e3", source: "e1", target: "e3", share: 4 / 9 },
    ]);
  });

  it("hands an empty graph nothing to lay out rather than dividing by an absent peak", () => {
    expect(toGraphElements({ nodes: [], edges: [] })).toEqual([]);
  });

  // The neighbourhood's one difference from the global view, and the reason it is a parameter
  // rather than a second mapping: exactly one node is the subject, and on the global view none
  // is — so the flag must be absent there, not false.
  it("marks the one name a neighbourhood is drawn around, and no other", () => {
    const marked = toGraphElements(view, "e2").filter((element) => "focus" in (element.data ?? {}));

    expect(marked).toHaveLength(1);
    expect(marked[0]!.data!.id).toBe("e2");
    expect(marked[0]!.data!.focus).toBe(true);
  });

  it("marks nothing when the focus is not among the drawn names", () => {
    expect(toGraphElements(view, "gone")).toEqual(toGraphElements(view));
  });
});
