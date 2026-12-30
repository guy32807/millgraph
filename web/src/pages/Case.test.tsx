// What a person sees and can press, for each state of a case. The server checks all of this again.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Case, Me } from "../api";
import { CasePage } from "./Case";

const tom: Me = { id: "tom", name: "Tom", title: "quality lead", role: "approver", model: "", today: "2027-01-11" };
const priya: Me = { ...tom, id: "priya", name: "Priya", role: "planner" };
const waiting: Case = {
  id: 7,
  title: "Bad heat",
  status: "approval",
  opened_by: "Priya",
  opened_at: "2027-01-11T08:00:00Z",
  notice: "Lot L-4471 is bad.",
  model: "",
  pause_id: "p-1",
  pause: { kind: "approval", proposal: { summary: "Hold one lot.", actions: [{ kind: "hold_lot", lot: "L-4471" }], open_points: [] } },
  tokens: 0,
  actions: [],
};
let sent: { url: string; body: unknown }[];
let answer: () => Response;

function show(c: Case, me: Me) {
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (init?.method !== "POST") return Response.json(c);
    sent.push({ url, body: JSON.parse(String(init.body)) });
    return answer();
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/cases/7"]}>
        <Routes>
          <Route path="/cases/:id" element={<CasePage me={me} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  sent = [];
  answer = () => Response.json({});
  vi.stubGlobal("EventSource", class { close() {} });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("an approver approves exactly the proposal on the screen", async () => {
  show(waiting, tom);
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect(sent).toEqual([{ url: "/api/cases/7/reply", body: { pause: "p-1", verdict: "approve", text: "" } }]);
});

test("a change needs a reason", async () => {
  show(waiting, tom);
  const change = await screen.findByRole("button", { name: "Ask for a change" });
  expect(change).toHaveProperty("disabled", true);
  await userEvent.type(screen.getByLabelText(/Comment/), "Not L-4472");
  await userEvent.click(change);
  expect(sent[0]?.body).toEqual({ pause: "p-1", verdict: "change", text: "Not L-4472" });
});

test("a planner sees the proposal without buttons", async () => {
  show(waiting, priya);
  await screen.findByText(/Only an approver can decide/);
  expect(screen.queryByRole("button")).toBeNull();
});

test("nobody approves a case they opened", async () => {
  show({ ...waiting, opened_by: "Tom" }, tom);
  await screen.findByText(/somebody else must decide/);
  expect(screen.queryByRole("button")).toBeNull();
});

test("being too late is explained", async () => {
  answer = () => Response.json({ detail: "Somebody has already answered." }, { status: 409 });
  show(waiting, tom);
  await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Somebody has already answered.");
});

test("a question gets an answer without a verdict", async () => {
  show({ ...waiting, status: "question", pause: { kind: "question", question: "Which lot?" } }, priya);
  await userEvent.type(await screen.findByLabelText(/Your answer/), "L-4501");
  await userEvent.click(screen.getByRole("button", { name: "Send the answer" }));
  expect(sent[0]?.body).toEqual({ pause: "p-1", text: "L-4501" });
});
