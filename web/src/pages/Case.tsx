import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router";
import { call, type Case, type Me, type Span, type Step, useCase, useReply, useSteps } from "../api";
import { LineageMap } from "../LineageMap";
import { Actions, Badge, OpenPoints, Problem } from "../ui";

export function CasePage({ me }: { me: Me }) {
  const { id = "" } = useParams();
  const found = useCase(id);
  const steps = useSteps(id);
  if (found.error)
    return (
      <main>
        <Problem error={found.error} />
      </main>
    );
  if (!found.data) return <main>Loading…</main>;
  const c = found.data;
  const event = steps.findLast((s) => s.kind === "event")?.data.event as { subjects: string[]; kind: string } | undefined;
  const moving = c.status === "working" || c.status === "queued";
  return (
    <main>
      <div className="title">
        <h1>{c.title}</h1>
        <Badge status={c.status} />
      </div>
      <blockquote className="notice">{c.notice}</blockquote>
      <div className="two">
        <section>
          <h2>What the team did</h2>
          <ol className="steps" aria-live="polite">
            {steps.map((s) => (
              <StepLine key={s.id} step={s} />
            ))}
            {moving && <li className="busy">Working…</li>}
          </ol>
          <Trace id={id} settled={!moving} tokens={c.tokens} model={c.model} />
        </section>
        <aside>
          <Decision key={c.pause_id} c={c} me={me} steps={steps} />
        </aside>
      </div>
      {event && event.kind !== "center_down" && (
        <section>
          <h2>What {event.subjects[0]} reaches</h2>
          <LineageMap lot={event.subjects[0]} />
        </section>
      )}
    </main>
  );
}

function StepLine({ step: s }: { step: Step }) {
  const lines = (s.data.problems ?? s.data.lessons ?? []) as string[];
  const args = (s.data.args ?? {}) as Record<string, unknown>;
  const jobs = (s.data.assignments ?? []) as { agent: string; task: string }[];
  const refused = s.data.ok === false;
  return (
    <li className={`step ${s.kind}${refused ? " refused" : ""}`}>
      <span className="who">{s.who}</span>
      <div>
        {s.kind === "tool" ? (
          <details>
            <summary>
              <code>{s.text}</code> {Object.values(args).flat().join(", ")}
              {refused && " (refused)"}
            </summary>
            <pre>{String(s.data.result)}</pre>
          </details>
        ) : (
          <p>{s.kind === "refused" ? `Result sent back: ${s.text}` : s.text}</p>
        )}
        {jobs.map((j, i) => (
          <p key={i} className="dim">
            {j.agent}: {j.task}
          </p>
        ))}
        {lines.length > 0 && (
          <ul>
            {lines.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
      </div>
    </li>
  );
}

function Decision({ c, me, steps }: { c: Case; me: Me; steps: Step[] }) {
  const [text, setText] = useState("");
  const reply = useReply(String(c.id));
  const send = (verdict?: string) => reply.mutate({ pause: c.pause_id!, verdict, text });
  if (c.status === "question" && c.pause?.kind === "question")
    return (
      <form
        className="panel"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <h2>The team asks you</h2>
        <p>{c.pause.question}</p>
        <label>
          Your answer
          <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} required maxLength={500} />
        </label>
        {reply.error && <Problem error={reply.error} />}
        <button disabled={reply.isPending}>Send the answer</button>
      </form>
    );
  if (c.status === "approval" && c.pause?.kind === "approval") {
    const { proposal } = c.pause;
    const cannot =
      me.role !== "approver"
        ? "Only an approver can decide. Switch to Tom or Nadia at the top."
        : me.name === c.opened_by
          ? "You opened this case, so somebody else must decide."
          : "";
    return (
      <div className="panel">
        <h2>Proposal</h2>
        <p>{proposal.summary}</p>
        <Actions actions={proposal.actions} />
        <OpenPoints points={proposal.open_points} />
        {cannot ? (
          <p className="problem">{cannot}</p>
        ) : (
          <>
            <label>
              Comment (needed if you want a change)
              <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} maxLength={500} />
            </label>
            {reply.error && <Problem error={reply.error} />}
            <div className="buttons">
              <button disabled={reply.isPending} onClick={() => send("approve")}>
                Approve
              </button>
              <button className="quiet" disabled={reply.isPending || !text.trim()} onClick={() => send("change")}>
                Ask for a change
              </button>
              <button className="quiet" disabled={reply.isPending} onClick={() => send("reject")}>
                Reject
              </button>
            </div>
          </>
        )}
      </div>
    );
  }
  if (c.status === "done")
    return (
      <div className="panel">
        <h2>Carried out</h2>
        <Actions actions={c.actions.map((a) => a.data)} done />
        <p className="dim">Messages to customers are drafts. A person sends them.</p>
      </div>
    );
  if (c.status === "handed_over" || c.status === "failed") {
    const last = (steps.findLast((s) => s.kind === "check")?.data.problems ?? []) as string[];
    const stopped = c.status === "failed";
    return (
      <div className="panel">
        <h2>{stopped ? "The case has stopped" : "This one is yours"}</h2>
        <p>
          {stopped
            ? "A service didn't answer, even after several tries. Open the case again later."
            : "The team has no proposal that meets every rule. Nothing was changed."}
        </p>
        <ul>
          {last.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      </div>
    );
  }
  return (
    <div className="panel">
      <h2>{c.status === "rejected" ? "Rejected" : "Proposal"}</h2>
      <p className="dim">
        {c.status === "rejected" ? "Nothing was changed." : "It appears here once it meets every rule of the policy."}
      </p>
    </div>
  );
}

function Trace({ id, settled, tokens, model }: { id: string; settled: boolean; tokens: number; model: string }) {
  const [open, setOpen] = useState(false);
  const spans = useQuery({
    queryKey: ["trace", id, settled],
    queryFn: () => call<Span[]>(`/cases/${id}/trace`),
    enabled: open,
  });
  const depth = new Map<string, number>();
  for (const s of spans.data ?? []) depth.set(s.id, s.parent_id ? (depth.get(s.parent_id) ?? 0) + 1 : 0);
  const longest = Math.max(1, ...(spans.data ?? []).map((s) => s.ms));
  return (
    <details className="trace" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Timing and tokens</summary>
      <p className="dim">
        {model || "Fixed rules, no model"}. {tokens.toLocaleString("en-US")} tokens so far.
      </p>
      {spans.error && <Problem error={spans.error} />}
      <table>
        <thead>
          <tr>
            <th>Step</th>
            <th>Tokens</th>
            <th>Time</th>
          </tr>
        </thead>
        <tbody>
          {spans.data?.map((s) => (
            <tr key={s.id}>
              <td style={{ paddingLeft: 8 + (depth.get(s.id) ?? 0) * 14 }}>{s.name.replace(/^(invoke_agent|execute_tool) /, "")}</td>
              <td>{String(s.data["gen_ai.usage.total_tokens"] ?? "")}</td>
              <td>
                <meter min={0} max={longest} value={s.ms} /> {s.ms < 1000 ? `${s.ms} ms` : `${(s.ms / 1000).toFixed(1)} s`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
