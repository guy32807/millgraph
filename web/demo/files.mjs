/** Collects what the demo needs from the rest of the project: node demo/files.mjs [--into-dist] */
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFile, mkdir, readdir, readFile, writeFile } from "node:fs/promises";

const at = (path) => new URL(path, import.meta.url);
const services = at("../../services/");
const read = (path) => readFile(path, "utf8");
const OURS = ["actions", "agent", "api", "auth", "config", "db", "documents", "evals", "facts", "graph", "memory", "policy", "rules", "sellers", "team", "toolbox", "tools_server", "types", "worker"];

/** The graph is built by the real build, which also validates it and draws the conclusions. */
export async function collect() {
  const graph = execFileSync("uv", ["run", "python", "-m", "millgraph.export"], { cwd: services, encoding: "utf8", maxBuffer: 1e8, stdio: ["ignore", "pipe", "ignore"] });
  const files = { "graph.ru": graph, "eval_runs.json": await read(at("eval_runs.json")), "millgraph/scenarios.json": await read(new URL("millgraph/scenarios.json", services)) };
  for (const name of OURS) files[`millgraph/${name}.py`] = await read(new URL(`millgraph/${name}.py`, services));
  for (const name of await readdir(at("python/"))) if (name.endsWith(".py")) files[name] = await read(at(`python/${name}`));
  const folder = new URL("millgraph/migrations/", services);
  const migrations = await Promise.all((await readdir(folder)).filter((name) => name.endsWith(".sql")).sort().map((name) => read(new URL(name, folder))));
  return { files, migrations };
}

/** Pyodide, and only the Python packages that are needed. Its own list has their hashes, so a wrong file is noticed. */
export async function packages(out) {
  const pyodide = at("../node_modules/pyodide/");
  await mkdir(out, { recursive: true });
  await Promise.all(["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip"].map((name) => copyFile(new URL(name, pyodide), new URL(name, out))));
  const lock = JSON.parse(await read(new URL("pyodide-lock.json", pyodide)));
  const { version } = JSON.parse(await read(new URL("package.json", pyodide)));
  const key = (name) => name.toLowerCase().replaceAll("_", "-");
  const all = new Map(Object.entries(lock.packages).map(([name, p]) => [key(name), [name, p]]));
  const needed = {};
  const add = (name) => {
    const [id, found] = all.get(key(name));
    if (needed[id]) return;
    needed[id] = found;
    found.depends.forEach(add);
  };
  ["pydantic", "fastapi", "httpx"].forEach(add);
  await Promise.all(
    Object.values(needed).map(async ({ file_name, sha256 }) => {
      const right = (bytes) => createHash("sha256").update(bytes).digest("hex") === sha256;
      const there = await readFile(new URL(file_name, out)).catch(() => null);
      if (there && right(there)) return;
      const answer = await fetch(`https://cdn.jsdelivr.net/pyodide/v${version}/full/${file_name}`);
      const bytes = Buffer.from(await answer.arrayBuffer());
      if (!answer.ok || !right(bytes)) throw new Error(`${file_name} isn't the expected file (${answer.status})`);
      await writeFile(new URL(file_name, out), bytes);
    }),
  );
  await writeFile(new URL("pyodide-lock.json", out), JSON.stringify({ ...lock, packages: needed }));
}

if (process.argv.includes("--into-dist")) {
  const dist = at("../dist/");
  await packages(new URL("py/", dist));
  await writeFile(new URL("py/millgraph.json", dist), JSON.stringify(await collect()));
  await copyFile(at("vercel.json"), new URL("vercel.json", dist));
}
