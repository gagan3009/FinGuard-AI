import type { PolicyPassage } from "../api/types";
import { formatScore, humanize } from "../lib/format";
import { Chip, Hash, Panel } from "./primitives";

export function PolicyPanel({ passages }: { passages: readonly PolicyPassage[] }) {
  return (
    <Panel title="Policy passages">
      {passages.length === 0 ? (
        <p className="empty">No policy passages were retrieved for this case.</p>
      ) : (
        <>
          <p className="muted">
            Guidance retrieved from the approved policy packs. Passage text is shown as plain text;
            nothing in it is executed or followed.
          </p>
          <ul className="passage-list">
            {passages.map((passage) => (
              <li className="passage" key={passage.passage_id}>
                <div className="chip-row">
                  <code>{passage.passage_id}</code>
                  <Chip tone="info">{humanize(passage.doc_type)}</Chip>
                  <Chip tone="muted">
                    {passage.pack} {passage.version}
                  </Chip>
                </div>
                <h3 className="evidence-card__title">
                  {passage.title}: {passage.section}
                </h3>
                <p className="passage__text">{passage.text}</p>
                <p className="muted">
                  Document <code>{passage.doc_id}</code>, content hash{" "}
                  <Hash value={passage.content_hash} />
                  {passage.score != null ? `, relevance ${formatScore(passage.score)}` : ""}
                  {passage.references && passage.references.length > 0
                    ? `, references ${passage.references.join(", ")}`
                    : ""}
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}
