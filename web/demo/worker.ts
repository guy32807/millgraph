/** Keeps Millgraph away from the page's own thread, so that loading and thinking never freeze it. */
import { PGlite } from "@electric-sql/pglite";
import init, { Store } from "oxigraph/web.js";
import graphEngine from "oxigraph/web_bg.wasm?url";
import { createEngine } from "./engine.mjs";

export type Ask = { id: number; method: string; address: string; body: string; stream?: boolean; leave?: boolean };
export type Told = { id: number; status?: number; text?: string; piece?: string; failed?: string };

const folder = new URL("/py/", self.location.origin).href;
const tell = (told: Told) => self.postMessage(told);

async function start() {
  const { loadPyodide } = await import(/* @vite-ignore */ `${folder}pyodide.mjs`);
  const [python, { files, migrations }] = await Promise.all([
    loadPyodide({ indexURL: folder }),
    fetch(`${folder}millgraph.json`).then((r) => r.json()),
    init({ module_or_path: graphEngine }),
  ]);
  const engine = await createEngine({ python, PGlite, Store, files, migrations });
  engine.examples().catch((error) => console.error("The examples failed:", error));
  return engine;
}

const engine = start();
self.onmessage = async ({ data }: MessageEvent<Ask>) => {
  const { id, method, address, body, stream, leave } = data;
  try {
    const running = await engine;
    if (leave) return running.leave(id);
    const answer = await running.ask(method, address, body, stream ? (piece: string) => tell({ id, piece }) : undefined, id);
    tell({ id, ...answer });
  } catch (error) {
    tell({ id, failed: String(error) });
  }
};
