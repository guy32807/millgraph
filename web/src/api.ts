import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { DEMO } from "./demo";

export type Status = "queued" | "working" | "question" | "approval" | "done" | "rejected" | "handed_over" | "failed";
export type Person = { id: string; name: string; title: string; role: "planner" | "approver" };
export type Me = Person & { model: string; today: string };
export type Action = {
  kind: "hold_lot" | "use_lot" | "buy" | "move" | "tell_customer";
  lot?: string | null;
  work_order?: string | null;
  instead_of?: string | null;
  qty?: number | null;
  quote?: string | null;
  center?: string | null;
  start?: string | null;
  order?: string | null;
  text?: string | null;
};
export type Proposal = { summary: string; actions: Action[]; open_points: { about: string; reason: string }[] };
export type Pause = { kind: "question"; question: string } | { kind: "approval"; proposal: Proposal };
export type Summary = { id: number; title: string; status: Status; opened_by: string; opened_at: string };
export type Case = Summary & {
  notice: string;
  model: string;
  pause_id: string | null;
  pause: Pause | null;
  tokens: number;
  actions: { n: number; kind: Action["kind"]; data: Action; done_at: string }[];
};
export type Step = { id: number; at: string; who: string; kind: string; text: string; data: Record<string, unknown> };
export type Span = { id: string; parent_id: string | null; trace_id: string; name: string; started_at: string; ms: number; data: Record<string, unknown> };
export type Lineage = {
  start: string;
  lots: { id: string; part: string; on_hand: number; held: boolean }[];
  work_orders: { id: string; part: string; state: string; start: string }[];
  orders: { id: string; customer: string; state: string; due: string }[];
  links: [string, string][];
};
export type EvalResult = {
  name: string;
  outcome: "solved" | "asked" | "handed over" | "wrong";
  why: string[];
  seconds: number;
  tokens: number;
  written: number;
  drafts: number;
  rescued: string[];
};
export type EvalRun = { id: number; at: string; model: string; mode: "team" | "solo"; price: [number, number] | null; results: EvalResult[] };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** In the demo, Millgraph runs in this page and answers itself. */
const send = async (address: string, init: RequestInit) => (DEMO ? (await import("../demo/client")).send(address, init) : fetch(address, init));

export async function call<T>(path: string, body?: unknown): Promise<T> {
  const reply = await send(`/api${path}`, {
    method: body ? "POST" : "GET",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  }).catch(() => {
    throw new ApiError(0, DEMO ? "The demo didn't start. Check your connection, and load the page again." : "The server can't be reached. Check that Millgraph is running.");
  });
  const data = await reply.json().catch(() => null);
  if (reply.ok) return data as T;
  const detail = data?.detail;
  throw new ApiError(reply.status, typeof detail === "string" ? detail : (detail?.[0]?.msg ?? "Something went wrong. Try again."));
}

const MOVING: Status[] = ["queued", "working"];
const again = (count: number, e: Error) => !(e instanceof ApiError && e.status >= 400 && e.status < 500) && count < 2;
export const useMe = () => useQuery({ queryKey: ["me"], queryFn: () => call<Me>("/me"), retry: again });
export const useCases = () => useQuery({ queryKey: ["cases"], queryFn: () => call<Summary[]>("/cases"), refetchInterval: 3000, retry: again });
export const useCase = (id: string) =>
  useQuery({
    queryKey: ["case", id],
    queryFn: () => call<Case>(`/cases/${id}`),
    refetchInterval: (q) => (q.state.data && MOVING.includes(q.state.data.status) ? 1000 : 5000),
    retry: again,
  });
export const useLineage = (lot: string) =>
  useQuery({ queryKey: ["lineage", lot], queryFn: () => call<Lineage>(`/graph/${encodeURIComponent(lot)}`), enabled: Boolean(lot), retry: again });

export function useReply(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { pause: string; verdict?: string; text: string }) => call(`/cases/${id}/reply`, body),
    // Also after a refusal: it often means that somebody else was faster.
    onSettled: () => client.invalidateQueries({ queryKey: ["case", id] }),
  });
}

/** The steps of a case as they happen. The browser reconnects by itself, and says which step it has seen last. */
export function useSteps(id: string): Step[] {
  const [steps, setSteps] = useState<Step[]>([]);
  useEffect(() => {
    setSteps([]);
    const address = `/api/cases/${id}/events`;
    const hear = (data: string) => {
      const step = JSON.parse(data) as Step;
      setSteps((old) => (old.some((s) => s.id === step.id) ? old : [...old, step]));
    };
    if (DEMO) {
      const listening = import("../demo/client").then(({ listen }) => listen(address, hear));
      return () => void listening.then((stop) => stop());
    }
    const source = new EventSource(address);
    source.onmessage = (m) => hear(m.data);
    return () => source.close();
  }, [id]);
  return steps;
}
