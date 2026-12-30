import { expect, test } from "vitest";
import type { Lineage } from "./api";
import { describe as say, place } from "./words";

const lineage = (links: [string, string][], start = "L-1"): Lineage => {
  const ids = [...new Set([start, ...links.flat()])];
  return {
    start,
    links,
    lots: ids.filter((i) => i.startsWith("L")).map((id) => ({ id, part: "C-100", on_hand: 2, held: id === "L-2" })),
    work_orders: ids.filter((i) => i.startsWith("WO")).map((id) => ({ id, part: "A-200", state: "done", start: "2027-01-04" })),
    orders: ids.filter((i) => i.startsWith("SO")).map((id) => ({ id, customer: "Calder Aviation", state: "shipped", due: "2027-02-01" })),
  };
};
const columns = (l: Lineage) => Object.fromEntries(place(l).map((p) => [p.id, p.column]));

test("each thing stands to the right of everything that leads to it", () => {
  // WO-9 gets L-1 directly, and also through L-2. The longer way decides.
  const found = columns(lineage([["L-1", "WO-9"], ["L-1", "WO-1"], ["WO-1", "L-2"], ["L-2", "WO-9"], ["WO-9", "SO-1"]]));
  expect(found).toEqual({ "L-1": 0, "WO-1": 1, "L-2": 2, "WO-9": 3, "SO-1": 4 });
});

test("no two things share a place", () => {
  const places = place(lineage([["L-1", "WO-1"], ["L-1", "WO-2"], ["L-1", "WO-3"]])).map((p) => `${p.column}/${p.row}`);
  expect(new Set(places).size).toBe(places.length);
});

test("a circle in the data doesn't hang the page", () => {
  expect(place(lineage([["L-1", "WO-1"], ["WO-1", "L-2"], ["L-2", "WO-1"]]))).toHaveLength(3);
});

test("a purchase order can be the start", () => {
  expect(place(lineage([["PO-1", "WO-1"]], "PO-1"))[0]).toMatchObject({ id: "PO-1", column: 0, note: "purchase order" });
});

test("an action reads as a sentence", () => {
  expect(say({ kind: "use_lot", work_order: "WO-810", qty: 30, lot: "L-4480", instead_of: "L-4471" })).toBe(
    "Give WO-810 30 from lot L-4480, instead of L-4471",
  );
});
