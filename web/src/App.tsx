import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, NavLink, Route, Routes } from "react-router";
import { ApiError, call, type Person, useMe } from "./api";
import { DEMO, SOURCE } from "./demo";
import { CasePage } from "./pages/Case";
import { Cases } from "./pages/Cases";
import { Evaluations } from "./pages/Evaluations";
import { GraphPage } from "./pages/Graph";
import { Problem } from "./ui";

export function App() {
  return (
    <>
      {DEMO && <About />}
      <Desk />
    </>
  );
}

const About = () => (
  <aside className="about">
    <strong>Demo with invented data.</strong> Millgraph's own agents, rules and database run inside this page, with fixed rules in
    place of an AI model. A reload starts over. <a href={SOURCE}>See the code and the full system</a>
  </aside>
);

function Desk() {
  const me = useMe();
  if (me.isPending)
    return (
      <main className="narrow">
        <h1>Millgraph</h1>
        <p>A supplier sends bad news. A team of agents finds out what it touches and what can be done. You decide.</p>
        <p role="status">{DEMO ? "Starting the factory in your browser. The first time takes a few seconds…" : "Loading…"}</p>
      </main>
    );
  if (me.error instanceof ApiError && me.error.status === 401) return <SignIn />;
  if (me.error)
    return (
      <main className="narrow">
        <Problem error={me.error} />
      </main>
    );
  return (
    <>
      <header>
        <Link to="/" className="brand">
          Millgraph
        </Link>
        <nav aria-label="Pages">
          <NavLink to="/" end>
            Cases
          </NavLink>
          <NavLink to="/graph">Graph</NavLink>
          <NavLink to="/evaluations">Evaluations</NavLink>
        </nav>
        <Switcher name={me.data.name} />
      </header>
      <Routes>
        <Route path="/" element={<Cases />} />
        <Route path="/cases/:id" element={<CasePage me={me.data} />} />
        <Route path="/graph" element={<GraphPage />} />
        <Route path="/evaluations" element={<Evaluations />} />
        <Route
          path="*"
          element={
            <main>
              <h1>There is no such page</h1>
              <Link to="/">Go to the cases</Link>
            </main>
          }
        />
      </Routes>
    </>
  );
}

function usePeople() {
  const client = useQueryClient();
  const people = useQuery({ queryKey: ["people"], queryFn: () => call<Person[]>("/people") });
  const [error, setError] = useState<Error | null>(null);
  const become = (person: string) =>
    call("/sign-in", { person })
      .then(() => client.invalidateQueries({ queryKey: ["me"] }))
      .catch(setError);
  return { people, become, error: error ?? people.error };
}

function SignIn() {
  const { people, become, error } = usePeople();
  return (
    <main className="narrow">
      <h1>Millgraph</h1>
      <p>A supplier sends bad news. A team of agents finds out what it touches and what can be done. You decide.</p>
      <h2>Who are you today?</h2>
      {error && <Problem error={error} />}
      <div className="stack">
        {people.data?.map((p) => (
          <button key={p.id} className="pick" onClick={() => become(p.id)}>
            <strong>{p.name}</strong>
            <span>
              {p.title}. {p.role === "approver" ? "Opens cases, and decides on those of others." : "Opens cases."}
            </span>
          </button>
        ))}
      </div>
      <p className="dim">Practice people, without passwords. The factory and its data are invented.</p>
    </main>
  );
}

function Switcher({ name }: { name: string }) {
  const { people, become } = usePeople();
  return (
    <label className="switcher">
      You are
      <select value={people.data?.find((p) => p.name === name)?.id ?? ""} onChange={(e) => become(e.target.value)}>
        {people.data?.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}, {p.title.toLowerCase()}
          </option>
        ))}
      </select>
    </label>
  );
}
