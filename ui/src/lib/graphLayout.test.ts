import { describe, expect, it } from "vitest";
import type { GraphView } from "../api/types";
import { GRAPH_HEIGHT, GRAPH_WIDTH, layoutGraph } from "./graphLayout";

const graph: GraphView = {
  center_id: "A",
  hops: 2,
  nodes: [
    { node_id: "A", node_type: "account", label: "Account A" },
    { node_id: "B", node_type: "account", label: "Account B" },
    { node_id: "D", node_type: "device", label: "Pixel 8" },
    { node_id: "P", node_type: "beneficiary", label: "Payee" },
    { node_id: "Z", node_type: "account", label: "Unconnected" },
  ],
  edges: [
    { source: "A", target: "D", edge_type: "uses_device" },
    { source: "B", target: "D", edge_type: "uses_device" },
    { source: "A", target: "P", edge_type: "pays_beneficiary" },
    { source: "A", target: "P", edge_type: "pays_beneficiary", attrs: { count: 2 } },
    { source: "A", target: "MISSING", edge_type: "transfers_to" },
  ],
};

function positions(view: GraphView) {
  const layout = layoutGraph(view);
  return new Map(layout.nodes.map((n) => [n.node.node_id, [n.x, n.y, n.ring]]));
}

describe("layoutGraph", () => {
  it("puts the alerted account in the centre and others on rings by hop distance", () => {
    const layout = layoutGraph(graph);
    const byId = new Map(layout.nodes.map((n) => [n.node.node_id, n]));
    expect(byId.get("A")).toMatchObject({ x: GRAPH_WIDTH / 2, y: GRAPH_HEIGHT / 2, ring: 0, isCenter: true });
    expect(byId.get("D")?.ring).toBe(1);
    expect(byId.get("B")?.ring).toBe(2);
  });

  it("places unreachable nodes on the outermost ring instead of dropping them", () => {
    const layout = layoutGraph(graph);
    const outer = layout.nodes.find((n) => n.node.node_id === "Z");
    expect(outer).toBeDefined();
    expect(outer?.ring).toBe(3);
    expect(layout.maxRing).toBe(3);
    expect(layout.nodes).toHaveLength(graph.nodes.length);
  });

  it("drops links that point at unknown nodes and keeps the rest", () => {
    const layout = layoutGraph(graph);
    expect(layout.edges).toHaveLength(4);
    expect(layout.edges.every((e) => e.edge.target !== "MISSING")).toBe(true);
  });

  it("separates parallel links so both stay visible", () => {
    const parallel = layoutGraph(graph).edges.filter((e) => e.edge.target === "P");
    expect(parallel).toHaveLength(2);
    expect(parallel[0]?.path).not.toBe(parallel[1]?.path);
  });

  it("draws the same picture for the same graph whatever the input order", () => {
    const shuffled: GraphView = { ...graph, nodes: [...graph.nodes].reverse(), edges: [...graph.edges].reverse() };
    expect(positions(shuffled)).toEqual(positions(graph));
  });
});
