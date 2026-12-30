import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { call, useCases } from "../api";
import { Badge, Problem } from "../ui";

type Example = { title: string; notice: string; tests: string };

export function Cases() {
  const cases = useCases();
  return (
    <main className="two">
      <section>
        <h1>Cases</h1>
        {cases.error && <Problem error={cases.error} />}
        {cases.data?.length === 0 && <p className="dim">No cases yet. Open the first one with a notice from a supplier.</p>}
        <ul className="rows">
          {cases.data?.map((c) => (
            <li key={c.id}>
              <Link to={`/cases/${c.id}`}>{c.title}</Link>
              <span className="dim">
                Case {c.id}, opened by {c.opened_by}
              </span>
              <Badge status={c.status} />
            </li>
          ))}
        </ul>
      </section>
      <NewCase />
    </main>
  );
}

function NewCase() {
  const go = useNavigate();
  const client = useQueryClient();
  const examples = useQuery({ queryKey: ["examples"], queryFn: () => call<Example[]>("/examples") });
  const [title, setTitle] = useState("");
  const [notice, setNotice] = useState("");
  const [tests, setTests] = useState("");
  const open = useMutation({
    mutationFn: () => call<{ id: number }>("/cases", { title, notice }),
    onSuccess: ({ id }) => {
      client.invalidateQueries({ queryKey: ["cases"] });
      go(`/cases/${id}`);
    },
  });
  const choose = (name: string) => {
    const e = examples.data?.find((x) => x.title === name);
    setTitle(e?.title ?? "");
    setNotice(e?.notice ?? "");
    setTests(e?.tests ?? "");
  };
  return (
    <section className="panel">
      <h2>Open a case</h2>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          open.mutate();
        }}
      >
        <label>
          Start from an example
          <select onChange={(e) => choose(e.target.value)} defaultValue="">
            <option value="">Write my own</option>
            {examples.data?.map((e) => (
              <option key={e.title}>{e.title}</option>
            ))}
          </select>
        </label>
        {tests && <p className="dim">{tests}.</p>}
        <label>
          Title
          <input value={title} onChange={(e) => setTitle(e.target.value)} required minLength={3} maxLength={120} />
        </label>
        <label>
          What does the notice say?
          <textarea value={notice} onChange={(e) => setNotice(e.target.value)} required minLength={10} maxLength={5000} rows={6} />
        </label>
        {open.error && <Problem error={open.error} />}
        <button disabled={open.isPending}>Give it to the agents</button>
      </form>
    </section>
  );
}
