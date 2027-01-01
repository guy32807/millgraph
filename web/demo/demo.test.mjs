/** Runs the demo's engine in Node, and compares it with the full system: node --test demo/demo.test.mjs */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { PGlite } from "@electric-sql/pglite";
import { Store } from "oxigraph";
import { loadPyodide } from "pyodide";
import { createEngine } from "./engine.mjs";
import { collect, packages } from "./files.mjs";

const cache = new URL("../.demo/", import.meta.url);
await packages(cache);
const python = await loadPyodide({ indexURL: fileURLToPath(cache) });
const engine = await createEngine({ python, PGlite, Store, ...(await collect()) });
const ask = async (method, path, body) => {
  const { status, text } = await engine.ask(method, `/api${path}`, body ? JSON.stringify(body) : "");
  return { status, body: JSON.parse(text) };
};
const become = (person) => ask("POST", "/sign-in", { person });
async function open(title, notice) {
  return (await ask("POST", "/cases", { title, notice })).body.id;
}
async function settled(id) {
  for (let i = 0; i < 300; i++) {
    const { body } = await ask("GET", `/cases/${id}`);
    if (!["queued", "working"].includes(body.status)) return body;
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error(`case ${id} never settled`);
}

test("every evaluation case ends exactly as it does in the full system", async () => {
  const here = JSON.parse(await engine.demo.evaluate());
  const script = "import asyncio, json\nfrom millgraph import evals\nasync def all(): return [(await evals.run(s)).model_dump(mode='json') for s in evals.scenarios()]\nprint('RESULT' + json.dumps(asyncio.run(all())))";
  const out = execFileSync("uv", ["run", "python", "-c", script], { cwd: fileURLToPath(new URL("../../services/", import.meta.url)), encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
  const there = JSON.parse(out.split("RESULT")[1]);
  const same = (results) => results.map(({ seconds, ...rest }) => rest);
  assert.equal(here.length, 15);
  assert.deepEqual(same(here), same(there));
});

test("a case goes from the notice to the change, and only an approver decides", async () => {
  assert.equal((await ask("GET", "/me")).status, 401);
  await become("priya");
  const id = await open("Bad heat", "Brandt Titanium: the tensile test of lot L-4471 was wrong.");
  const waiting = await settled(id);
  assert.equal(waiting.status, "approval");
  const reply = (verdict, pause = waiting.pause_id) => ask("POST", `/cases/${id}/reply`, { pause, verdict, text: "Good. Ask for new certificates." });
  assert.equal((await reply("approve")).status, 403);
  await become("tom");
  assert.equal((await reply("approve", "an old page")).status, 409);
  assert.equal((await reply("approve")).status, 200);
  const done = await settled(id);
  assert.equal(done.status, "done");
  assert.equal(done.actions.length, 8);
  const graph = (await ask("GET", "/graph/L-4472")).body;
  assert.ok(graph.work_orders.some((w) => w.id === "WO-810"));
  assert.ok((await ask("GET", `/cases/${id}/trace`)).body.length > 10);

  await become("priya");
  const next = await open("Another one", "Brandt Titanium: lot L-4472 failed its test.");
  await settled(next);
  const { rows } = await engine.pg.query("SELECT data FROM events WHERE case_id = $1 AND kind = 'memory'", [next]);
  assert.match(rows[0].data.lessons[0], /Ask for new certificates/);
});

test("a question waits for a person, and the answer is used", async () => {
  const id = await open("Which one?", "Brandt Titanium: one of the two bar deliveries that we sent you in December has a wrong certificate.");
  const asked = await settled(id);
  assert.equal(asked.status, "question");
  await ask("POST", `/cases/${id}/reply`, { pause: asked.pause_id, text: "It was lot L-4480." });
  assert.notEqual((await settled(id)).status, "failed");
});

test("the steps of a case arrive one by one, and leaving ends it", async () => {
  const pieces = [];
  const all = engine.ask("GET", "/api/cases/1/events", "", (text) => pieces.push(text), 7);
  await new Promise((r) => setTimeout(r, 400));
  engine.leave(7);
  await all;
  assert.ok(pieces.length > 10);
  assert.match(pieces[0], /^id: \d+\ndata: \{/);
});

test("the API refuses here what it refuses there", async () => {
  assert.equal((await ask("POST", "/cases", { title: "x", notice: "short" })).status, 422);
  assert.equal((await ask("GET", "/cases/999")).status, 404);
  assert.equal((await ask("GET", "/graph/nonsense")).status, 404);
  process.nextTick(() => setTimeout(() => process.exit(process.exitCode ?? 0), 500)); // the worker never stops by itself
});
