import type { Action, Lineage, Status } from "./api";

export const STATUS: Record<Status, { text: string; tone: string }> = {
  queued: { text: "Waiting for a worker", tone: "busy" },
  working: { text: "Agents at work", tone: "busy" },
  question: { text: "Question for you", tone: "wait" },
  approval: { text: "Needs a decision", tone: "wait" },
  done: { text: "Carried out", tone: "good" },
  rejected: { text: "Rejected", tone: "" },
  handed_over: { text: "Handed to a person", tone: "bad" },
  failed: { text: "Stopped by an error", tone: "bad" },
};

export function describe(a: Action): string {
  switch (a.kind) {
    case "hold_lot":
      return `Hold lot ${a.lot}`;
    case "use_lot":
      return `Give ${a.work_order} ${a.qty} from lot ${a.lot}, instead of ${a.instead_of}`;
    case "buy":
      return `Buy ${a.qty} for ${a.work_order} with quote ${a.quote}, instead of ${a.instead_of}`;
    case "move":
      return `Run ${a.work_order} at ${a.center}, starting ${a.start}`;
    case "tell_customer":
      return `Prepare a message to the customer of ${a.order}`;
  }
}

export type Placed = { id: string; column: number; row: number; kind: "lot" | "work" | "order"; note: string; state: string };

/** Puts each thing one column to the right of everything that leads to it. */
export function place(l: Lineage): Placed[] {
  const column = new Map<string, number>([[l.start, 0]]);
  // A chain can't be longer than the number of things in it, so this ends even if the data had a circle.
  for (let i = 0; i <= l.links.length; i++) {
    let changed = false;
    for (const [from, to] of l.links) {
      const next = (column.get(from) ?? 0) + 1;
      if (next > (column.get(to) ?? 0) && next <= l.links.length) {
        column.set(to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const all: Omit<Placed, "column" | "row">[] = [
    ...l.lots.map((x) => ({ id: x.id, kind: "lot" as const, note: `${x.part}, ${x.on_hand} on hand`, state: x.held ? "on hold" : "" })),
    ...l.work_orders.map((x) => ({ id: x.id, kind: "work" as const, note: `makes ${x.part}`, state: x.state })),
    ...l.orders.map((x) => ({ id: x.id, kind: "order" as const, note: x.customer, state: x.state })),
  ];
  if (!all.some((x) => x.id === l.start)) all.unshift({ id: l.start, kind: "lot", note: "purchase order", state: "" });
  const rows = new Map<number, number>();
  return all.map((x) => {
    const c = column.get(x.id) ?? 0;
    const row = rows.get(c) ?? 0;
    rows.set(c, row + 1);
    return { ...x, column: c, row };
  });
}
