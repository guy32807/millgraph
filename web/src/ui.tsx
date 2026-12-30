import type { Action, Proposal, Status } from "./api";
import { describe, STATUS } from "./words";

export function Problem({ error }: { error: Error }) {
  return (
    <p className="problem" role="alert">
      {error.message}
    </p>
  );
}

export function Badge({ status }: { status: Status }) {
  const { text, tone } = STATUS[status];
  return <span className={`badge ${tone}`}>{text}</span>;
}

export function Actions({ actions, done = false }: { actions: Action[]; done?: boolean }) {
  if (!actions.length) return <p>Nothing has to be changed.</p>;
  return (
    <ol className="actions">
      {actions.map((a, i) => (
        <li key={i} className={done ? "ticked" : ""}>
          {describe(a)}
          {a.text && <blockquote>{a.text}</blockquote>}
        </li>
      ))}
    </ol>
  );
}

export function OpenPoints({ points }: { points: Proposal["open_points"] }) {
  if (!points.length) return null;
  return (
    <>
      <h3>Not solved</h3>
      <ul className="open">
        {points.map((p, i) => (
          <li key={i}>
            <strong>{p.about}</strong> {p.reason}
          </li>
        ))}
      </ul>
    </>
  );
}
