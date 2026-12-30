"""The team with fixed rules, and with a scripted model that makes the mistakes we have seen real models make."""

import httpx
import pytest
from conftest import Script
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from mcp import Client

from millgraph import evals, partner, rules
from millgraph.agent import clean, in_words, without_refs
from millgraph.network import NoAnswer, ask_for_quotes
from millgraph.team import build_team
from millgraph.toolbox import ToolFailed
from millgraph.tools_server import MAY_USE, Keys, key_for, make_server
from millgraph.types import Finding

CONFIG = {"configurable": {"thread_id": "1"}}
LATE = "Pell Sealing: PO-310 will arrive on 2027-02-08."
EVENT = [("finish", {"kind": "late_delivery", "subjects": ["PO-310"], "until": "2027-02-08"})]
SEALS = {"kind": "use_lot", "work_order": "WO-822", "lot": "L-4545", "qty": 4, "instead_of": "PO-310"}


def plan(agent, task):
    return [("finish", {"reason": "Next", "assignments": [{"agent": agent, "task": task}]})]


def finding(*actions, **more):
    return [("finish", {"summary": "Done", "actions": list(actions), **more})]


def draft(*actions):
    return [("finish", {"summary": "Take seals of type B.", "actions": list(actions)})]


def waits_for(state):
    return state["__interrupt__"][0].value["kind"]


@pytest.mark.parametrize("s", evals.scenarios(), ids=lambda s: s.name)
async def test_the_rules_never_hand_in_a_wrong_proposal(s):
    """They may ask a person. That is the point of a baseline: cheap, and safe."""
    result = await evals.run(s)
    messy = s.name in ("a delivery without a number", "three more weeks", "a machine without a number")
    assert result.outcome == ("asked" if messy else "solved"), result.why


async def test_a_model_solves_a_case(setup):
    model = Script(
        intake=[[("look_up", {"thing": "PO-310"})], EVENT],
        lead=[plan("sourcing", "Replace what PO-310 should bring")],
        sourcing=[[("stock", {"part": "C-140"}), ("alternates", {"part": "C-140"})], finding(SEALS)],
        writer=[draft(SEALS)],
    )
    setup.model = model
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": LATE}, CONFIG)
    assert waits_for(state) == "approval" and state["rescued"] == []
    assert state["used"] == 600 and state["written"] == 60


async def test_the_new_day_is_worked_out_by_code(setup):
    """A local model added three weeks to January 18, and got February 15."""
    later = [("finish", {"kind": "late_delivery", "subjects": ["PO-310"], "days_late": 21})]
    setup.model = Script(intake=[later])
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": "Three weeks more than promised"}, CONFIG)
    assert state["event"]["until"] == "2027-02-08"


async def test_a_draft_that_breaks_the_policy_goes_back_with_the_reason(setup, steps):
    model = Script(
        intake=[EVENT],
        lead=[plan("sourcing", "PO-310")],
        sourcing=[finding(SEALS)],
        writer=[draft({**SEALS, "lot": "L-4540"}), draft(SEALS)],
    )
    setup.model = model
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": LATE}, CONFIG)
    assert waits_for(state) == "approval" and state["drafts"] == 2
    assert "L-4540 has 2 free, and the proposal takes 4" in model.heard[-1][1]


async def test_the_rules_take_over_when_a_model_keeps_failing(setup, steps):
    wrong = draft({**SEALS, "lot": "L-4540"})
    setup.model = Script(
        intake=[EVENT], lead=[plan("sourcing", "PO-310")], sourcing=[finding(SEALS)], writer=[wrong, wrong, wrong]
    )
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": LATE}, CONFIG)
    assert waits_for(state) == "approval" and state["rescued"] == ["writer"]
    assert state["proposal"]["actions"][0]["lot"] == "L-4545"


async def test_a_model_that_is_away_doesnt_stop_the_case(setup, steps):
    setup.model = Script()  # every call fails
    heat = "Brandt Titanium: the tensile test of lot L-4471 was wrong."
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": heat}, CONFIG)
    assert waits_for(state) == "approval"
    assert set(state["rescued"]) == {"intake", "lead", "impact", "quality", "sourcing", "writer"}


async def test_a_day_that_means_nothing_does_no_harm(setup):
    """A local model gave a bad lot a day. The rules, which had to help, then thought that no work was affected."""
    lots = {"kind": "bad_lot", "subjects": ["L-4520", "L-4521"], "until": "2027-01-11"}
    setup.model = Script(intake=[[("finish", lots)]])  # and nobody else answers
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": "Two lots are bad."}, CONFIG)
    assert waits_for(state) == "approval"
    assert {p["about"] for p in state["proposal"]["open_points"]} == {"WO-812", "WO-831"}


async def test_a_case_has_a_budget(setup):
    setup.model, setup.limit = Script(intake=[EVENT], lead=[plan("sourcing", "PO-310")]), 100
    state = await build_team(setup, MemorySaver()).ainvoke({"notice": LATE}, CONFIG)
    assert waits_for(state) == "approval" and "lead" in state["rescued"]
    assert state["used"] == 100  # the first agent used it up, and nobody else asked the model


async def test_made_up_evidence_is_sent_back(setup, steps):
    fact = {"text": "L-8888 is free", "evidence": ["L-8888"]}
    setup.model = Script(
        intake=[EVENT],
        lead=[plan("sourcing", "PO-310")],
        sourcing=[finding(SEALS, facts=[fact]), finding(SEALS)],
        writer=[draft(SEALS)],
    )
    await build_team(setup, MemorySaver()).ainvoke({"notice": LATE}, CONFIG)
    assert ("sourcing", "refused", "No tool has returned L-8888. Use only what you have looked up.", {}) in steps


async def test_a_plan_must_fit_what_is_open(setup, steps):
    setup.model = Script(
        intake=[EVENT],
        lead=[plan("scheduling", "Move WO-822"), plan("sourcing", "Replace L-1234"), plan("sourcing", "PO-310")],
        sourcing=[finding(SEALS)],
        writer=[draft(SEALS)],
    )
    await build_team(setup, MemorySaver()).ainvoke({"notice": LATE}, CONFIG)
    refused = [text for who, kind, text, _ in steps if (who, kind) == ("lead", "refused")]
    assert refused == ["Nothing in still_open is left for scheduling.", "Nobody has reported L-1234."]


async def test_a_question_and_its_answer(setup):
    team = build_team(setup, MemorySaver())
    state = await team.ainvoke({"notice": "Corvid Steel: our lot L-4472 has failed a test."}, CONFIG)
    assert waits_for(state) == "question"
    state = await team.ainvoke(Command(resume="They mean L-4521, I called them."), CONFIG)
    assert waits_for(state) == "approval"
    assert [a["lot"] for a in state["proposal"]["actions"]] == ["L-4521"]


async def test_a_wish_for_another_lot(setup):
    team = build_team(setup, MemorySaver())
    state = await team.ainvoke({"notice": "Brandt Titanium: lot L-4471 failed its test."}, CONFIG)
    used = [a["lot"] for a in state["proposal"]["actions"] if a["kind"] == "use_lot"]
    assert used == ["L-4472", "L-4472"]
    wish = {"verdict": "change", "comment": "Not L-4472, it's from the same supplier", "by": "Tom"}
    state = await team.ainvoke(Command(resume=wish), CONFIG)
    used = [a["lot"] for a in state["proposal"]["actions"] if a["kind"] == "use_lot"]
    assert waits_for(state) == "approval" and used == ["L-4480", "L-4480"]


async def test_nothing_is_applied_without_a_yes(setup):
    applied = []

    async def apply(*args):
        applied.append(args)
        return []

    setup.apply = apply
    team = build_team(setup, MemorySaver())
    await team.ainvoke({"notice": LATE}, CONFIG)
    assert not applied
    state = await team.ainvoke(Command(resume={"verdict": "reject", "comment": "", "by": "Tom"}), CONFIG)
    assert state["outcome"] == "rejected" and not applied


async def test_each_agent_has_its_own_tools(graph):
    for agent, allowed in MAY_USE.items():
        async with Client(make_server(graph, agent)) as client:
            assert {t.name for t in (await client.list_tools()).tools} == allowed
    async with Client(make_server(graph, "quality")) as client:
        assert (await client.call_tool("trace", {"lot": "L-4471"})).is_error
    async with Client(make_server(graph)) as client:  # nobody
        assert (await client.list_tools()).tools == []


async def test_keys_cant_be_guessed():
    assert (await Keys().verify_token(key_for("impact"))).client_id == "impact"  # type: ignore[union-attr]
    for bad in ("", "impact", "impact.", key_for("impact") + "0", key_for("impact").replace("impact", "solo")):
        assert await Keys().verify_token(bad) is None


async def test_the_partner(tools, steps):
    transport = httpx.ASGITransport(partner.app())
    first, again = [await ask_for_quotes("C-140", 6, transport) for _ in range(2)]
    assert [q.supplier for q in first] == ["S-60", ""] and first == again
    assert await ask_for_quotes("A-200", 2, transport) == []
    with pytest.raises(NoAnswer):
        await ask_for_quotes("C-140", -1, transport)

    async def say(*args, **data):
        steps.append(args)

    async with tools.open("impact", say) as box:
        with pytest.raises(ToolFailed):  # only sourcing may talk to the outside
            await box.call("get_quotes", part="C-140", qty=6)


async def test_the_partner_wants_a_key(monkeypatch):
    app = partner.app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://partner") as http:
        assert (await http.get("/.well-known/agent-card.json")).status_code == 200
        assert (await http.post("/a2a", json={})).status_code == 401


def test_habits_of_models():
    given = {"lot": "L\u20114471", "work_order": "", "list": ["WO\u2013810"], "none": None}
    assert clean(given) == {"lot": "L-4471", "list": ["WO-810"]}
    found = Finding.model_validate(
        {
            "summary": "x",
            "facts": [{"text": "quoted a row", "evidence": ['{"id": "L-4471"}']}, {"text": "no proof", "evidence": []}],
        }
    )
    assert [f.evidence for f in found.facts] == [["L-4471"]]
    words = in_words(without_refs(Finding.model_json_schema()))
    assert '"hold_lot" | "use_lot"' in words and "$ref" not in words


def test_dates_in_a_notice():
    from conftest import TODAY

    assert str(rules.last_date("until 2027-01-22, not 2027-01-15", TODAY)) == "2027-01-22"
    assert str(rules.last_date("runs again on January 25", TODAY)) == "2027-01-25"
    assert rules.last_date("since 2026-12-01", TODAY) is None
