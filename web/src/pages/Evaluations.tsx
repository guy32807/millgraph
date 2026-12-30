import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { call, type EvalResult, type EvalRun } from "../api";
import { Problem } from "../ui";

const TONE = { solved: "good", asked: "wait", "handed over": "wait", wrong: "bad" };
const count = (r: EvalRun, outcome: EvalResult["outcome"]) => r.results.filter((x) => x.outcome === outcome).length;
const sum = (r: EvalRun, f: (x: EvalResult) => number) => r.results.reduce((n, x) => n + f(x), 0);

/** Prices are in dollars for a million tokens. */
export function cost(r: EvalRun): string {
  if (!r.model || r.model.startsWith("ollama:")) return "$0";
  if (!r.price) return "unknown";
  const [read, write] = r.price;
  return `$${((sum(r, (x) => x.tokens - x.written) * read + sum(r, (x) => x.written) * write) / 1e6).toFixed(2)}`;
}

export function Evaluations() {
  const runs = useQuery({ queryKey: ["evals"], queryFn: () => call<EvalRun[]>("/evals") });
  const [chosen, setChosen] = useState<number | null>(null);
  const run = runs.data?.find((r) => r.id === chosen) ?? runs.data?.[0];
  return (
    <main>
      <h1>Evaluations</h1>
      <p>
        The same cases every time, with answers worked out by hand. Asking a person is safe and costs time. A wrong proposal
        that looks right is the result to fear.
      </p>
      {runs.error && <Problem error={runs.error} />}
      {runs.data?.length === 0 && (
        <p>
          No runs yet. In the services folder: <code>uv run python -m millgraph.evals --save</code>
        </p>
      )}
      {run && (
        <>
          <div className="wide">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Who</th>
                  <th>Solved</th>
                  <th>Asked</th>
                  <th>Handed over</th>
                  <th>Wrong</th>
                  <th>Needed the rules</th>
                  <th>Seconds a case</th>
                  <th>Cost</th>
                </tr>
              </thead>
              <tbody>
                {runs.data?.map((r) => (
                  <tr key={r.id} className={r.id === run.id ? "chosen" : ""}>
                    <td>
                      <button className="link" onClick={() => setChosen(r.id)}>
                        {r.model || "Fixed rules"}
                      </button>
                    </td>
                    <td>{r.mode === "team" ? "team" : "one agent"}</td>
                    <td>
                      {count(r, "solved")} of {r.results.length}
                    </td>
                    <td>{count(r, "asked")}</td>
                    <td>{count(r, "handed over")}</td>
                    <td className={count(r, "wrong") ? "alarm" : ""}>{count(r, "wrong")}</td>
                    <td>{r.results.filter((x) => x.rescued.length).length}</td>
                    <td>{(sum(r, (x) => x.seconds) / r.results.length).toFixed(1)}</td>
                    <td>{cost(r)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h2>Case by case: {run.model || "fixed rules"}</h2>
          <ul className="rows">
            {run.results.map((x) => (
              <li key={x.name}>
                <strong>{x.name}</strong>
                <span className="dim">
                  {x.why.join(" ") || `${x.seconds} s, ${x.drafts} ${x.drafts === 1 ? "draft" : "drafts"}.`}
                  {x.rescued.length > 0 && ` The rules helped: ${x.rescued.join(", ")}.`}
                </span>
                <span className={`badge ${TONE[x.outcome]}`}>{x.outcome}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </main>
  );
}
