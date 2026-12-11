import type { GraphEdge, GraphNode, GraphNodeType, GraphView } from "../api/types";
import { formatAttrs, humanize } from "./format";

export const GRAPH_WIDTH = 760;
export const GRAPH_HEIGHT = 560;
export const NODE_RADIUS = 14;
export const CENTER_RADIUS = 18;

const MARGIN = 78;
const TYPE_ORDER: Record<GraphNodeType, number> = {
  account: 0,
  customer: 1,
  device: 2,
  beneficiary: 3,
};

export interface PlacedNode {
  node: GraphNode;
  x: number;
  y: number;
  /** Hops from the centre node; nodes not connected to it share the outermost ring. */
  ring: number;
  isCenter: boolean;
}

export interface PlacedEdge {
  id: string;
  edge: GraphEdge;
  path: string;
  labelX: number;
  labelY: number;
  /** Short text shown on hover or focus. */
  label: string;
  /** Full sentence for assistive technology and tooltips. */
  description: string;
}

export interface GraphLayout {
  width: number;
  height: number;
  nodes: PlacedNode[];
  edges: PlacedEdge[];
  rings: { rx: number; ry: number }[];
  maxRing: number;
  centerId: string | null;
}

function rank(node: GraphNode): number {
  return TYPE_ORDER[node.node_type] ?? 99;
}

function compareNodes(a: GraphNode, b: GraphNode): number {
  return (
    rank(a) - rank(b) ||
    a.label.localeCompare(b.label, "en") ||
    a.node_id.localeCompare(b.node_id, "en")
  );
}

function num(value: number): string {
  return value.toFixed(1);
}

/** Hop distance from the centre over undirected edges. Unreachable nodes are left out. */
function hopDistances(
  centerId: string | null,
  adjacency: Map<string, Set<string>>,
): Map<string, number> {
  const hops = new Map<string, number>();
  if (!centerId) return hops;
  hops.set(centerId, 0);
  const queue = [centerId];
  for (let i = 0; i < queue.length; i += 1) {
    const current = queue[i] as string;
    const next = (hops.get(current) ?? 0) + 1;
    for (const neighbour of adjacency.get(current) ?? []) {
      if (!hops.has(neighbour)) {
        hops.set(neighbour, next);
        queue.push(neighbour);
      }
    }
  }
  return hops;
}

/** Angle measured clockwise from the top, in [0, 2*PI). */
function fromTop(angle: number): number {
  const full = Math.PI * 2;
  return (((angle + Math.PI / 2) % full) + full) % full;
}

function edgeGeometry(
  from: PlacedNode,
  to: PlacedNode,
  canonical: { dx: number; dy: number },
  offset: number,
): Pick<PlacedEdge, "path" | "labelX" | "labelY"> {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const dist = Math.hypot(dx, dy);
  if (dist < 1e-6) {
    const top = from.y - NODE_RADIUS;
    return {
      path: `M ${num(from.x - 8)} ${num(top)} C ${num(from.x - 44)} ${num(top - 46)}, ${num(from.x + 44)} ${num(top - 46)}, ${num(from.x + 8)} ${num(top)}`,
      labelX: from.x,
      labelY: top - 40,
    };
  }
  const ux = dx / dist;
  const uy = dy / dist;
  const pad = NODE_RADIUS + 4;
  const sx = from.x + ux * pad;
  const sy = from.y + uy * pad;
  const ex = to.x - ux * pad;
  const ey = to.y - uy * pad;
  const mx = (sx + ex) / 2;
  const my = (sy + ey) / 2;
  if (offset === 0) {
    return { path: `M ${num(sx)} ${num(sy)} L ${num(ex)} ${num(ey)}`, labelX: mx, labelY: my };
  }
  const cLen = Math.hypot(canonical.dx, canonical.dy) || 1;
  const px = -canonical.dy / cLen;
  const py = canonical.dx / cLen;
  return {
    path: `M ${num(sx)} ${num(sy)} Q ${num(mx + px * offset * 2)} ${num(my + py * offset * 2)} ${num(ex)} ${num(ey)}`,
    labelX: mx + px * offset,
    labelY: my + py * offset,
  };
}

/**
 * Deterministic layout: the centre node in the middle, every other node on a concentric ring by
 * hop distance. Within a ring nodes are ordered by where their inner-ring neighbours sit, which
 * keeps edges short, then by type and label, so the same graph always produces the same picture.
 */
export function layoutGraph(
  graph: GraphView,
  width = GRAPH_WIDTH,
  height = GRAPH_HEIGHT,
): GraphLayout {
  const nodes = graph.nodes;
  const known = new Set(nodes.map((node) => node.node_id));
  const edges = graph.edges.filter((edge) => known.has(edge.source) && known.has(edge.target));
  const centerId = known.has(graph.center_id) ? graph.center_id : (nodes[0]?.node_id ?? null);

  const adjacency = new Map<string, Set<string>>();
  for (const node of nodes) adjacency.set(node.node_id, new Set());
  for (const edge of edges) {
    adjacency.get(edge.source)?.add(edge.target);
    adjacency.get(edge.target)?.add(edge.source);
  }

  const hops = hopDistances(centerId, adjacency);
  let maxHop = 0;
  for (const value of hops.values()) maxHop = Math.max(maxHop, value);
  const detached = nodes.filter((node) => !hops.has(node.node_id));
  if (detached.length > 0) {
    maxHop += 1;
    for (const node of detached) hops.set(node.node_id, maxHop);
  }

  const cx = width / 2;
  const cy = height / 2;
  const rings: { rx: number; ry: number }[] = [];
  const maxRing = Math.max(1, maxHop);
  for (let ring = 1; ring <= maxHop; ring += 1) {
    rings.push({
      rx: ((width / 2 - MARGIN) * ring) / maxRing,
      ry: ((height / 2 - MARGIN) * ring) / maxRing,
    });
  }

  const placed = new Map<string, PlacedNode>();
  const angles = new Map<string, number>();
  const center = nodes.find((node) => node.node_id === centerId);
  if (center) {
    placed.set(center.node_id, { node: center, x: cx, y: cy, ring: 0, isCenter: true });
  }

  for (let ring = 1; ring <= maxHop; ring += 1) {
    const members = nodes
      .filter((node) => hops.get(node.node_id) === ring)
      .sort(compareNodes);
    const parentAngle = (node: GraphNode): number | null => {
      let sin = 0;
      let cos = 0;
      let count = 0;
      for (const neighbour of adjacency.get(node.node_id) ?? []) {
        const angle = angles.get(neighbour);
        if (angle !== undefined && hops.get(neighbour) === ring - 1 && ring > 1) {
          sin += Math.sin(angle);
          cos += Math.cos(angle);
          count += 1;
        }
      }
      return count > 0 ? fromTop(Math.atan2(sin, cos)) : null;
    };
    const keyed = members.map((node, index) => ({ node, index, angle: parentAngle(node) }));
    keyed.sort((a, b) => {
      if (a.angle !== null && b.angle !== null && a.angle !== b.angle) return a.angle - b.angle;
      if ((a.angle === null) !== (b.angle === null)) return a.angle === null ? 1 : -1;
      return a.index - b.index;
    });
    const radius = rings[ring - 1] ?? { rx: 0, ry: 0 };
    const total = keyed.length;
    keyed.forEach(({ node }, i) => {
      const stagger = ring % 2 === 0 ? Math.PI / total : 0;
      const theta = -Math.PI / 2 + (2 * Math.PI * i) / total + stagger;
      angles.set(node.node_id, theta);
      placed.set(node.node_id, {
        node,
        x: cx + radius.rx * Math.cos(theta),
        y: cy + radius.ry * Math.sin(theta),
        ring,
        isCenter: false,
      });
    });
  }

  const pairCount = new Map<string, number>();
  const pairKey = (edge: GraphEdge) =>
    edge.source < edge.target ? `${edge.source}\u0000${edge.target}` : `${edge.target}\u0000${edge.source}`;
  for (const edge of edges) pairCount.set(pairKey(edge), (pairCount.get(pairKey(edge)) ?? 0) + 1);
  const pairSeen = new Map<string, number>();

  const placedEdges: PlacedEdge[] = [];
  edges.forEach((edge, index) => {
    const from = placed.get(edge.source);
    const to = placed.get(edge.target);
    if (!from || !to) return;
    const key = pairKey(edge);
    const total = pairCount.get(key) ?? 1;
    const seen = pairSeen.get(key) ?? 0;
    pairSeen.set(key, seen + 1);
    const first = placed.get(edge.source < edge.target ? edge.source : edge.target);
    const second = placed.get(edge.source < edge.target ? edge.target : edge.source);
    const canonical = first && second ? { dx: second.x - first.x, dy: second.y - first.y } : { dx: 1, dy: 0 };
    const offset = (seen - (total - 1) / 2) * 26;
    const type = humanize(edge.edge_type);
    const attrs = formatAttrs(edge.attrs);
    placedEdges.push({
      id: `edge-${index}`,
      edge,
      ...edgeGeometry(from, to, canonical, offset),
      label: attrs ? `${type}: ${attrs}` : type,
      description: `${from.node.label} ${type.toLowerCase()} ${to.node.label}${attrs ? ` (${attrs})` : ""}`,
    });
  });

  return {
    width,
    height,
    nodes: [...placed.values()],
    edges: placedEdges,
    rings,
    maxRing,
    centerId,
  };
}
