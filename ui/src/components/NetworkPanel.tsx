import { useId } from "react";
import type { GraphEdgeType, GraphFinding, GraphNodeType, GraphView } from "../api/types";
import {
  CENTER_RADIUS,
  NODE_RADIUS,
  layoutGraph,
  type PlacedEdge,
  type PlacedNode,
} from "../lib/graphLayout";
import { formatAttrs, formatScalar, humanize, plural } from "../lib/format";
import { Disclosure, JsonView } from "./Disclosure";
import { Chip, Panel, TableWrap } from "./primitives";

const NODE_TYPES: GraphNodeType[] = ["account", "customer", "device", "beneficiary"];
const EDGE_TYPES: GraphEdgeType[] = ["transfers_to", "pays_beneficiary", "uses_device", "owned_by"];
const MAX_LABEL = 22;

function shorten(text: string): string {
  return text.length > MAX_LABEL ? `${text.slice(0, MAX_LABEL - 1)}…` : text;
}

/** Each node type has its own shape as well as its own colour, so colour is never the only cue. */
function NodeShape({ type, r }: { type: GraphNodeType; r: number }) {
  switch (type) {
    case "customer":
      return <rect className="graph-node__shape" x={-r} y={-r} width={2 * r} height={2 * r} rx={4} />;
    case "device":
      return (
        <polygon
          className="graph-node__shape"
          points={`0,${-r * 1.2} ${r * 1.2},0 0,${r * 1.2} ${-r * 1.2},0`}
        />
      );
    case "beneficiary":
      return (
        <polygon
          className="graph-node__shape"
          points={`0,${-r * 1.15} ${r * 1.1},${r * 0.9} ${-r * 1.1},${r * 0.9}`}
        />
      );
    default:
      return <circle className="graph-node__shape" r={r} />;
  }
}

function GraphNodeMark({ placed }: { placed: PlacedNode }) {
  const { node, x, y, isCenter } = placed;
  const r = isCenter ? CENTER_RADIUS : NODE_RADIUS;
  const attrs = formatAttrs(node.attrs);
  const description = `${humanize(node.node_type)} ${node.label}${isCenter ? " (the alerted account)" : ""}${attrs ? `: ${attrs}` : ""}`;
  return (
    <g
      className={`graph-node graph-node--${node.node_type}${isCenter ? " graph-node--center" : ""}`}
      transform={`translate(${x.toFixed(1)} ${y.toFixed(1)})`}
      role="img"
      aria-label={description}
    >
      <title>{description}</title>
      {isCenter ? <circle className="graph-node__halo" r={r + 5} /> : null}
      <NodeShape type={node.node_type} r={r} />
      <text className="graph-node__label" y={r + 16}>
        {shorten(node.label)}
      </text>
    </g>
  );
}

function GraphEdgeMark({ placed, markerId }: { placed: PlacedEdge; markerId: string }) {
  return (
    <g
      className={`graph-edge graph-edge--${placed.edge.edge_type}`}
      role="img"
      tabIndex={0}
      aria-label={placed.description}
    >
      <title>{placed.description}</title>
      <path className="graph-edge__hit" d={placed.path} />
      <path className="graph-edge__line" d={placed.path} markerEnd={`url(#${markerId})`} />
      <text className="graph-edge__label" x={placed.labelX} y={placed.labelY}>
        {placed.label}
      </text>
    </g>
  );
}

function Legend() {
  return (
    <ul className="graph-legend" aria-label="Legend">
      {NODE_TYPES.map((type) => (
        <li key={type}>
          <svg width="22" height="22" viewBox="-14 -14 28 28" aria-hidden="true" className={`graph-node graph-node--${type}`}>
            <NodeShape type={type} r={9} />
          </svg>
          {humanize(type)}
        </li>
      ))}
      {EDGE_TYPES.map((type) => (
        <li key={type}>
          <svg width="34" height="12" viewBox="0 0 34 12" aria-hidden="true" className={`graph-edge graph-edge--${type}`}>
            <path className="graph-edge__line" d="M 2 6 L 32 6" />
          </svg>
          {humanize(type)}
        </li>
      ))}
    </ul>
  );
}

export function GraphDiagram({ graph }: { graph: GraphView }) {
  const markerId = `arrow-${useId().replace(/[^A-Za-z0-9_-]/g, "")}`;
  const layout = layoutGraph(graph);
  const center = graph.nodes.find((node) => node.node_id === layout.centerId);
  const summary = `Network of ${plural(graph.nodes.length, "node")} and ${plural(graph.edges.length, "link")}, ${plural(graph.hops, "hop")} around ${center?.label ?? graph.center_id}. The same information is in the tables below.`;
  return (
    <div className="graph">
      <svg
        className="graph__svg"
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        role="group"
        aria-label={summary}
      >
        <defs>
          <marker
            id={markerId}
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path className="graph-edge__arrow" d="M 0 0 L 10 5 L 0 10 z" />
          </marker>
        </defs>
        {layout.rings.map((ring, index) => (
          <ellipse
            className="graph__ring"
            key={`ring-${index}`}
            cx={layout.width / 2}
            cy={layout.height / 2}
            rx={ring.rx}
            ry={ring.ry}
          />
        ))}
        {layout.edges.map((edge) => (
          <GraphEdgeMark placed={edge} markerId={markerId} key={edge.id} />
        ))}
        {layout.nodes.map((node) => (
          <GraphNodeMark placed={node} key={node.node.node_id} />
        ))}
      </svg>
    </div>
  );
}

export function GraphTables({ graph }: { graph: GraphView }) {
  const labels = new Map(graph.nodes.map((node) => [node.node_id, node.label]));
  const name = (id: string) => labels.get(id) ?? id;
  return (
    <Disclosure summary="Show the network as tables">
      <TableWrap label="Network nodes table">
        <table className="data-table">
          <caption className="table-caption">Nodes in the network</caption>
          <thead>
            <tr>
              <th scope="col">Node</th>
              <th scope="col">Type</th>
              <th scope="col">Label</th>
              <th scope="col">Attributes</th>
            </tr>
          </thead>
          <tbody>
            {graph.nodes.map((node) => (
              <tr key={node.node_id}>
                <th scope="row">
                  <code>{node.node_id}</code>
                  {node.node_id === graph.center_id ? " (alerted account)" : ""}
                </th>
                <td>{humanize(node.node_type)}</td>
                <td>{node.label}</td>
                <td>{formatAttrs(node.attrs) || "none"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
      <TableWrap label="Network links table">
        <table className="data-table">
          <caption className="table-caption">Links between nodes</caption>
          <thead>
            <tr>
              <th scope="col">From</th>
              <th scope="col">Link</th>
              <th scope="col">To</th>
              <th scope="col">Attributes</th>
            </tr>
          </thead>
          <tbody>
            {graph.edges.map((edge, index) => (
              <tr key={`${edge.source}-${edge.edge_type}-${edge.target}-${index}`}>
                <th scope="row">{name(edge.source)}</th>
                <td>{humanize(edge.edge_type)}</td>
                <td>{name(edge.target)}</td>
                <td>{formatAttrs(edge.attrs) || "none"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
    </Disclosure>
  );
}

export function FindingList({ findings }: { findings: readonly GraphFinding[] }) {
  if (findings.length === 0) {
    return <p className="empty">No network findings were recorded for this case.</p>;
  }
  return (
    <ul className="finding-list">
      {findings.map((finding) => {
        const metrics = Object.entries(finding.metrics ?? {});
        return (
          <li className="finding" key={finding.finding_id}>
            <div className="chip-row">
              <Chip tone="warn" glyph="!">
                {humanize(finding.kind)}
              </Chip>
              <code>{finding.finding_id}</code>
            </div>
            <h4>{finding.title}</h4>
            <p>{finding.description}</p>
            {metrics.length > 0 ? (
              <p className="metrics" aria-label="Finding metrics">
                {metrics.map(([key, value]) => (
                  <span key={key}>
                    <span className="muted">{humanize(key)}:</span> {formatScalar(value)}
                  </span>
                ))}
              </p>
            ) : null}
            {finding.node_ids && finding.node_ids.length > 0 ? (
              <p className="muted">Involves {finding.node_ids.join(", ")}.</p>
            ) : null}
            {finding.details && finding.details.length > 0 ? (
              <JsonView value={finding.details} label={`Details of ${finding.finding_id}`} />
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

interface NetworkPanelProps {
  graph: GraphView | null | undefined;
  findings: readonly GraphFinding[];
}

export function NetworkPanel({ graph, findings }: NetworkPanelProps) {
  return (
    <Panel title="Network and relationships">
      <p className="muted">
        Accounts, customers, devices and payees connected to the alerted account. Findings are
        computed by graph rules from the data; the diagram is an aid, and every link is also in
        the tables.
      </p>
      {graph && graph.nodes.length > 0 ? (
        <>
          {graph.truncated ? (
            <p className="alert alert--warn">
              The network was larger than the display limit, so it is truncated. The findings
              below were computed on the full network.
            </p>
          ) : null}
          <GraphDiagram graph={graph} />
          <Legend />
          <GraphTables graph={graph} />
        </>
      ) : (
        <p className="empty">No network neighbourhood was collected for this case.</p>
      )}
      <h3>Findings</h3>
      <FindingList findings={findings} />
    </Panel>
  );
}
