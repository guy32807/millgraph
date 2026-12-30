"""The team: who works when, what they pass on, and where a person decides.

    intake -> (ask a person) -> lead -> specialists, side by side -> lead -> ... -> write -> check -> person -> apply

LangGraph saves the state after every step. A case can wait for a person for days, and go on after a crash without
doing finished steps again.
"""

import json
import operator
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from . import policy, rules
from .agent import AgentFailed, Budget, get_model, run_agent
from .facts import THING_ID, Facts
from .toolbox import Tools
from .tracing import tracer
from .types import Event, Finding, Plan, Proposal, Quote

MAX_ROUNDS = 4
MAX_DRAFTS = 3
MAX_QUESTIONS = 2
Mode = Literal["team", "solo"]
INTAKE = (
    "You read a notice and say what happened, in terms that the graph knows. Look up what the notice only describes, "
    "such as a delivery on some day, or a machine by its name. Never calculate a day yourself: if the notice only says "
    "how much later something comes, use days_late. If more than one thing could be meant, or nothing fits, use the "
    "kind unclear and ask one short question."
)
LEAD = (
    "You lead the team. Decide who works next, and give each one a task with all the ids they need, because they see "
    "nothing else. The block still_open is worked out from the graph: exactly these things need an answer, and nothing "
    "more. You have no tools.\n"
    "- impact answers hold and tell_customer. For a late delivery, it reports which work can't wait.\n"
    "- quality reads certificates and procedures. Ask it once for a bad lot, together with impact.\n"
    "- sourcing answers replace. Name every source from still_open in one task.\n"
    "- scheduling answers move.\n"
    "Those who don't need each other's results can work at the same time."
)
ROLES = {
    "impact": (
        "You find how far a problem goes.\n"
        "- bad_lot: call trace for each suspect lot. Suggest hold_lot for every lot in the answer with on_hand above 0, "
        "the suspect one too. Suggest tell_customer for every order whose state is shipped, with a draft of two "
        "sentences that promises nothing.\n"
        "- late_delivery: call needs for the purchase order. Only work that starts before the new day in `until` is "
        "affected. Report it as facts. There is nothing to hold.\n"
        "Leave open points to the others."
    ),
    "quality": (
        "Call certificates for each suspect lot, and search_documents once. The notice may withdraw a certificate that "
        "still says pass, and then the lot counts as not certified. Report what this means for the case. "
        "Suggest no actions and no open points."
    ),
    "sourcing": (
        "You find parts for planned work orders.\n"
        "1. The needs are in still_open, under replace. Answer each of them, and nothing else.\n"
        "2. For each need, call stock for its part. A lot fits if it is certified, not held, not suspect, and its free "
        "quantity is enough for everything you take from it. Suggest use_lot, with the source as instead_of.\n"
        "3. If none fits, call alternates. An approval counts only if its programme is the programme of the need. Then "
        "call stock for the alternate.\n"
        "4. If none fits, call get_quotes. A quote fits if it has a supplier id and arrives by the day the work starts. "
        "Suggest buy.\n"
        "5. If nothing fits, make one open point about the work order."
    ),
    "scheduling": (
        "You find a place and a day for the work orders in still_open, under move. Call center_options for each. Take the option that is on_time and ends first, and suggest move with "
        "exactly its center and start. If none is on time, make an open point about the work order."
    ),
}
WRITER = (
    "You write the proposal for the person who decides, from the reports of the specialists. Take over every action "
    "that answers something in must_be_solved, with exactly the same ids, quantities and days, and every open point "
    "that remains. Leave out the rest. Nothing has been carried out yet, so don't write as if it had. If a policy "
    "refused your last draft, change what it names and nothing else."
)
SOLO = "You work alone. Do all of this yourself, and then hand in the proposal.\n" + "\n".join(ROLES.values())


class State(TypedDict, total=False):
    notice: str
    answers: Annotated[list[str], operator.add]
    event: dict
    findings: Annotated[list[dict], operator.add]
    quotes: Annotated[list[dict], operator.add]
    lessons: list[str]
    rounds: int
    next: list[dict]
    drafts: int
    proposal: dict
    problems: list[str]
    comment: str
    decision: dict
    outcome: str
    # Read by the budget. The specialists run side by side, so each adds only what it used itself.
    used: Annotated[int, operator.add]
    written: Annotated[int, operator.add]
    rescued: Annotated[list[str], operator.add]  # who failed, so that the rules had to help


@dataclass
class Setup:
    """Everything that differs between the worker, the tests and the evaluations."""

    facts: Facts
    tools: Tools
    say: Callable[..., Awaitable[None]]
    today: date
    limit: int
    model: Any = ""  # a name such as ollama:gpt-oss:20b, a model object, or empty for the rules
    apply: Callable[[Event, Proposal, list[Quote]], Awaitable[list[str]]] | None = None
    recall: Callable[[Event], Awaitable[list[str]]] | None = None
    learn: Callable[[Event, dict], Awaitable[None]] | None = None


def block(name: str, content: Any) -> str:
    text = content if isinstance(content, str) else json.dumps(content, default=str)
    return f"<{name}>\n{text.replace(f'</{name}>', '')}\n</{name}>"


def build_team(setup: Setup, checkpointer: Any = None, mode: Mode = "team") -> Any:
    facts, today = setup.facts, setup.today
    model = get_model(setup.model) if isinstance(setup.model, str) and setup.model else setup.model or None

    def budget(state: State) -> Budget:
        return Budget(max(0, setup.limit - state.get("used", 0)))

    def saying(who: str):
        async def say(kind: str, text: str, **data: Any) -> None:
            await setup.say(who, kind, text, **data)

        return say

    async def rescue(who: str, error: AgentFailed) -> None:
        await setup.say(who, "rescue", f"{error} The fixed rules take over.")

    async def intake(state: State) -> dict:
        say, spent, rescued = saying("intake"), budget(state), []
        notice, answers = state["notice"], state.get("answers", [])
        event = None
        if model:
            task = f"Today is {today}.\n{block('notice', notice)}"
            if answers:
                task += (
                    "\nA person at our factory answered your question. This counts more than the notice:\n"
                    + "\n".join(answers)
                )
            with tracer.start_as_current_span("invoke_agent intake"):
                async with setup.tools.open("intake", say) as box:
                    try:  # inside, because an error that leaves the tool connection arrives wrapped in a group
                        event = await run_agent(model, INTAKE, task, Event, spent, box, say=say)
                    except AgentFailed as e:
                        await rescue("intake", e)
                        rescued = ["intake"]
        event = await with_day(facts, event or rules.intake(notice, answers, today))
        # A person's answer settles which thing is meant. Otherwise the notice has to fit what we know.
        question = await policy.check_event(facts, event, "" if answers else notice)
        out: dict[str, Any] = {
            "used": spent.used,
            "written": spent.written,
            "rescued": rescued,
        }
        if question:
            return {
                **out,
                "event": Event(kind="unclear", question=question).model_dump(mode="json"),
            }
        await say(
            "event",
            f"{event.kind.replace('_', ' ')}: {', '.join(event.subjects)}",
            event=event.model_dump(mode="json"),
        )
        lessons = await setup.recall(event) if setup.recall else []
        if lessons:
            await say("memory", "Earlier decisions that may help", lessons=lessons)
        return {**out, "event": event.model_dump(mode="json"), "lessons": lessons}

    def after_intake(state: State) -> str:
        if state["event"]["kind"] != "unclear":
            return "solo" if mode == "solo" and model else "lead"
        return "ask" if len(state.get("answers", [])) < MAX_QUESTIONS else "hand_over"

    async def ask(state: State) -> dict:
        # This node starts again from its first line when the answer comes. So nothing before interrupt may do harm.
        answer = interrupt({"kind": "question", "question": state["event"]["question"]})
        return {"answers": [answer]}

    async def lead(state: State) -> dict:
        event, findings, rounds = (
            Event(**state["event"]),
            state.get("findings", []),
            state.get("rounds", 0),
        )
        spent, rescued, plan = budget(state), [], None
        wish = state.get("comment", "") if rounds == 0 else ""  # a wish opens everything again, for one round
        still_open = (await policy.situation(facts, event)).open_for([] if wish else findings)
        if rounds >= MAX_ROUNDS or (findings and not still_open):
            # No model is asked whether the list is empty.
            await setup.say("lead", "plan", "Everything affected has an answer. Now the proposal.")
            return {"next": []}
        if model:
            task = "\n".join(
                [
                    block("event", state["event"]),
                    block("still_open", still_open),
                    block("reports", findings),
                    block("earlier_decisions", state.get("lessons", [])),
                    f"The person who decides wants this changed: {wish}" if wish else "",
                    f"You have {MAX_ROUNDS - rounds} rounds left.",
                ]
            )
            try:
                with tracer.start_as_current_span("invoke_agent lead"):
                    plan = await run_agent(
                        model,
                        LEAD,
                        task,
                        Plan,
                        spent,
                        verify=fair_plan(state["event"], findings, still_open),
                        say=saying("lead"),
                    )
            except AgentFailed as e:
                await rescue("lead", e)
                rescued = ["lead"]
        plan = plan or rules.plan(event, findings, wish)
        chosen = [a.model_dump() for a in plan.assignments]
        await setup.say("lead", "plan", plan.reason, assignments=chosen)
        return {
            "next": chosen,
            "rounds": rounds + 1,
            "used": spent.used,
            "written": spent.written,
            "rescued": rescued,
        }

    def after_lead(state: State) -> list[Send] | str:
        # Each specialist gets only what it needs. They run side by side, and lead waits for all of them.
        return [
            Send(
                "specialist",
                {
                    "assignment": a,
                    "event": state["event"],
                    "used": state.get("used", 0),
                    "comment": state.get("comment", ""),
                },
            )
            for a in state["next"]
        ] or "write"

    async def specialist(state: Any) -> dict:
        name, task = state["assignment"]["agent"], state["assignment"]["task"]
        event, spent, say, rescued, finding = (
            Event(**state["event"]),
            budget(state),
            saying(name),
            [],
            None,
        )
        await say("start", task)
        with tracer.start_as_current_span(f"invoke_agent {name}"):
            async with setup.tools.open(name, say) as box:
                if model:
                    comment = f"\nThe person who decides said: {state['comment']}" if state["comment"] else ""
                    still_open = (await policy.situation(facts, event)).open_for([])
                    known = set(THING_ID.findall(json.dumps([task, state["event"], still_open])))
                    parts = [
                        block("event", state["event"]),
                        block("still_open", still_open),
                        f"Your task: {task}{comment}",
                    ]
                    text = f"Today is {today}.\n" + "\n".join(parts)
                    try:
                        finding = await run_agent(
                            model,
                            ROLES[name],
                            text,
                            Finding,
                            spent,
                            box,
                            verify=lambda f: unseen(f, box.seen | known),
                            say=say,
                        )
                    except AgentFailed as e:
                        await rescue(name, e)
                        rescued = [name]
                if finding is None:
                    if rescued:
                        task = rules_task(name, event, await affected(facts, event))
                    finding = await rules.specialist(name, task, event, box)
                quotes = [q.model_dump(mode="json") for q in box.quotes]
        report = {"agent": name, **finding.model_dump(mode="json")}
        await say("finding", finding.summary, finding=report)
        return {
            "findings": [report],
            "quotes": quotes,
            "used": spent.used,
            "written": spent.written,
            "rescued": rescued,
        }

    async def write(state: State) -> dict:
        event, findings, spent, rescued = (
            Event(**state["event"]),
            state.get("findings", []),
            budget(state),
            [],
        )
        drafts, proposal, quotes = state.get("drafts", 0) + 1, None, []
        if model and drafts <= MAX_DRAFTS:
            must = (await policy.situation(facts, event)).open_for([])
            blocks = [block("event", state["event"]), block("must_be_solved", must), block("reports", findings)]
            task = "\n".join([*blocks, feedback(state)])
            try:
                with tracer.start_as_current_span("invoke_agent writer"):
                    proposal = await run_agent(model, WRITER, task, Proposal, spent, say=saying("writer"))
            except AgentFailed as e:
                await rescue("writer", e)
                rescued = ["writer"]
        elif model:
            # The team couldn't satisfy the policy. The rules try once, from the start.
            await setup.say(
                "writer",
                "rescue",
                "The proposal still breaks the policy. The fixed rules try once.",
            )
            rescued = ["writer"]
            findings, quotes = await by_rules(setup, event)
        proposal = proposal or rules.propose(event, findings)
        await setup.say(
            "writer",
            "proposal",
            proposal.summary,
            proposal=proposal.model_dump(mode="json"),
        )
        return {
            "proposal": proposal.model_dump(mode="json"),
            "drafts": drafts,
            "quotes": quotes,
            "used": spent.used,
            "written": spent.written,
            "rescued": rescued,
        }

    async def solo(state: State) -> dict:
        assert model
        event, spent, say = Event(**state["event"]), budget(state), saying("solo")
        drafts, rescued, proposal = state.get("drafts", 0) + 1, [], None
        must = (await policy.situation(facts, event)).open_for([])
        task = f"Today is {today}.\n{block('event', state['event'])}\n{block('still_open', must)}\n{feedback(state)}"
        async with setup.tools.open("solo", say) as box:
            try:
                proposal = await run_agent(model, SOLO, task, Proposal, spent, box, say=say)
            except AgentFailed as e:
                await rescue("solo", e)
                rescued = ["solo"]
            quotes = [q.model_dump(mode="json") for q in box.quotes]
        if proposal is None:
            findings, quotes = await by_rules(setup, event)
            proposal = rules.propose(event, findings)
        await say("proposal", proposal.summary, proposal=proposal.model_dump(mode="json"))
        return {
            "proposal": proposal.model_dump(mode="json"),
            "drafts": drafts,
            "quotes": quotes,
            "used": spent.used,
            "written": spent.written,
            "rescued": rescued,
        }

    async def check(state: State) -> dict:
        proposal, quotes = (
            Proposal(**state["proposal"]),
            [Quote(**q) for q in state.get("quotes", [])],
        )
        problems = await policy.check(facts, Event(**state["event"]), proposal, quotes, today)
        await setup.say(
            "policy",
            "check",
            f"{len(problems)} problems" if problems else "Every rule is met",
            problems=problems,
        )
        return {"problems": problems}

    def after_check(state: State) -> str:
        if not state["problems"]:
            return "decide"
        tries = MAX_DRAFTS + 1 if model and mode == "team" else MAX_DRAFTS if model else 1
        if state["drafts"] < tries:
            return "solo" if mode == "solo" and model else "write"
        return "hand_over"

    async def decide(state: State) -> Command:
        decision = interrupt({"kind": "approval", "proposal": state["proposal"]})
        if decision["verdict"] == "change":
            update = {
                "decision": decision,
                "comment": decision["comment"],
                "rounds": 0,
                "drafts": 0,
            }
            return Command(goto="solo" if mode == "solo" and model else "lead", update=update)
        return Command(
            goto="apply" if decision["verdict"] == "approve" else "close",
            update={"decision": decision},
        )

    async def apply(state: State) -> dict:
        assert setup.apply
        event, quotes = (
            Event(**state["event"]),
            [Quote(**q) for q in state.get("quotes", [])],
        )
        problems = await setup.apply(event, Proposal(**state["proposal"]), quotes)
        if problems:
            await setup.say(
                "policy",
                "check",
                "The factory has changed since the proposal",
                problems=problems,
            )
        return {"problems": problems}

    async def close(state: State) -> dict:
        approved = state["decision"]["verdict"] == "approve"
        if setup.learn:
            await setup.learn(Event(**state["event"]), state["decision"])
        await setup.say(
            "desk",
            "done",
            "Carried out" if approved else "Rejected, and nothing was changed",
        )
        return {"outcome": "done" if approved else "rejected"}

    async def hand_over(state: State) -> dict:
        await setup.say(
            "desk",
            "done",
            "The team couldn't solve this, so a person has to",
            problems=state.get("problems", []),
        )
        return {"outcome": "handed_over"}

    graph = StateGraph(State)
    for node in (
        intake,
        ask,
        lead,
        specialist,
        write,
        solo,
        check,
        apply,
        close,
        hand_over,
    ):
        graph.add_node(node.__name__, node)
    graph.add_node("decide", decide, destinations=("apply", "close", "lead", "solo"))
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after_intake, ["ask", "lead", "solo", "hand_over"])
    graph.add_edge("ask", "intake")
    graph.add_conditional_edges("lead", after_lead, ["specialist", "write"])
    graph.add_edge("specialist", "lead")
    graph.add_edge("write", "check")
    graph.add_edge("solo", "check")
    graph.add_conditional_edges("check", after_check, ["decide", "write", "solo", "hand_over"])
    graph.add_conditional_edges(
        "apply",
        lambda s: "hand_over" if s["problems"] else "close",
        ["close", "hand_over"],
    )
    graph.add_edge("close", END)
    graph.add_edge("hand_over", END)
    return graph.compile(checkpointer=checkpointer)


async def with_day(facts: Facts, event: Event) -> Event:
    """Three weeks later than what? The graph knows the promised day, and code adds up better than a model."""
    if event.kind == "late_delivery" and event.days_late and (due := await facts.promised(event.subjects[0])):
        return event.model_copy(update={"until": due + timedelta(days=event.days_late), "days_late": None})
    return event


def feedback(state: State) -> str:
    out = []
    if state.get("problems"):
        out += [
            block("your_last_draft", state["proposal"]),
            "The policy refused it:",
            *(f"- {p}" for p in state["problems"]),
        ]
    if state.get("comment"):
        out.append(f"The person who decides wants this changed: {state['comment']}")
    return "\n".join(out)


def unseen(finding: Finding, seen: set[str]) -> str | None:
    """A fact needs evidence that a tool has really returned."""
    if made_up := {i for f in finding.facts for i in f.evidence} - seen:
        return f"No tool has returned {', '.join(sorted(made_up))}. Use only what you have looked up."
    return None


def fair_plan(event: dict, findings: list[dict], still_open: dict) -> Callable[[Plan], str | None]:
    """A specialist sees only its task. So the ids must be in it, and somebody must have reported them."""
    asked = [f["agent"] for f in findings]
    known = set(THING_ID.findall(json.dumps([event, findings, still_open])))

    def verify(plan: Plan) -> str | None:
        for a in plan.assignments:
            if made_up := set(THING_ID.findall(a.task)) - known:
                return f"Nobody has reported {', '.join(sorted(made_up))}."
            if asked.count(a.agent) >= 2:
                return f"{a.agent} has reported twice already. Work with that."
            for agent, what in (("sourcing", "replace"), ("scheduling", "move")):
                if a.agent == agent and what not in still_open:
                    return f"Nothing in still_open is left for {agent}."
            if not THING_ID.search(a.task):
                return f"The task for {a.agent} has no id in it, and {a.agent} sees nothing else."
        return "At least one specialist has to look first." if not plan.assignments and not findings else None

    return verify


async def affected(facts: Facts, event: Event) -> list[str]:
    """Every supply that planned work can no longer count on."""
    if event.kind != "bad_lot":
        return event.subjects
    return sorted((await policy.situation(facts, event)).blocked)


def rules_task(name: str, event: Event, sources: list[str]) -> str:
    return f"{name}: {', '.join(sources if name == 'sourcing' else event.subjects)}"


async def by_rules(setup: Setup, event: Event) -> tuple[list[dict], list[dict]]:
    """Findings and quotes from the fixed rules alone, for a proposal that doesn't need a model."""
    findings, quotes, sources = [], [], await affected(setup.facts, event)
    for name in ("scheduling",) if event.kind == "center_down" else ("impact", "sourcing"):

        async def say(kind: str, text: str, name: str = name, **data: Any) -> None:
            await setup.say(name, kind, text, **data)

        async with setup.tools.open(name, say) as box:
            found = await rules.specialist(name, rules_task(name, event, sources), event, box)
            findings.append({"agent": name, **found.model_dump(mode="json")})
            quotes += [q.model_dump(mode="json") for q in box.quotes]
    return findings, quotes
