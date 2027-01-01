/** Answers the page's requests from the engine in this browser. Nothing is sent to a server. */
import type { Ask, Told } from "./worker";

let worker: Worker | undefined;
let last = 0;
const waiting = new Map<number, (told: Told) => void>();

function running(): Worker {
  if (worker) return worker;
  worker = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
  worker.onerror = (e) => {
    console.error("The demo stopped:", e.message);
    worker?.terminate();
    worker = undefined; // the next request starts it again
    for (const [id, tell] of waiting) tell({ id, failed: e.message });
    waiting.clear();
  };
  worker.onmessage = ({ data }: MessageEvent<Told>) => waiting.get(data.id)?.(data);
  return worker;
}

export function send(address: string, init: RequestInit): Promise<Response> {
  const id = ++last;
  return new Promise((resolve, reject) => {
    waiting.set(id, ({ status, text, failed }) => {
      waiting.delete(id);
      if (failed !== undefined) {
        console.error("The demo failed:", failed);
        reject(new Error(failed));
      } else resolve(new Response(text, { status }));
    });
    running().postMessage({ id, method: init.method ?? "GET", address, body: (init.body as string) ?? "" } satisfies Ask);
  });
}

/** What an EventSource does in the full system. */
export function listen(address: string, hear: (data: string) => void): () => void {
  const id = ++last;
  waiting.set(id, ({ piece }) => {
    const data = piece?.split("\n").find((line) => line.startsWith("data: "));
    if (data) hear(data.slice(6));
  });
  running().postMessage({ id, method: "GET", address, body: "", stream: true } satisfies Ask);
  return () => {
    waiting.delete(id);
    worker?.postMessage({ id, method: "", address: "", body: "", leave: true } satisfies Ask);
  };
}
