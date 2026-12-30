"""Whole cases, with a real PostgreSQL: crashes, races, and people who change their mind."""

import asyncio

import httpx
import pytest

from millgraph import actions, api
from millgraph.auth import session_for
from millgraph.facts import Facts
from millgraph.worker import MAX_ATTEMPTS, Worker

HEAT = "Brandt Titanium: the tensile test of lot L-4471 was wrong."
LATE = "Pell Sealing: PO-310 will arrive on 2027-03-01."


@pytest.fixture
async def web(pool, graph):
    api.app.state.pool, api.app.state.graph = pool, graph
    async with httpx.AsyncClient(transport=httpx.ASGITransport(api.app), base_url="http://test") as http:
        yield http


def become(web, person):
    web.cookies.set("millgraph", session_for(person))


@pytest.fixture
def worker(pool, graph, tools):
    return Worker(pool, graph, tools, "first")


async def sql(pool, query, *args):
    async with pool.connection() as db:
        found = await db.execute(query, args)
        return await found.fetchall() if found.description else None


async def open_case(web, notice, title="A test"):
    become(web, "priya")
    return (await web.post("/api/cases", json={"title": title, "notice": notice})).json()["id"]


async def look(web, case):
    return (await web.get(f"/api/cases/{case}")).json()


async def decide(web, case, verdict="approve", text="", person="tom", pause=None):
    become(web, person)
    pause = pause or (await look(web, case))["pause_id"] or "none"
    return await web.post(f"/api/cases/{case}/reply", json={"pause": pause, "verdict": verdict, "text": text})


async def test_from_notice_to_change(web, worker, graph, pool):
    case = await open_case(web, HEAT)
    assert await worker.run_one()
    found = await look(web, case)
    assert found["status"] == "approval" and found["actions"] == []
    assert (await Facts(graph).lot("L-4471")).held is False  # nothing has changed yet

    assert (await decide(web, case, text="Good. Brandt must send new certificates.")).status_code == 200
    assert await worker.run_one()
    found = await look(web, case)
    assert found["status"] == "done" and len(found["actions"]) == 8

    facts = Facts(graph)
    assert (await facts.lot("L-4471")).held and await facts.needs("L-4471") == []
    assert (await facts.lot("L-4472")).free == 30  # 80, and 50 are promised now
    # The work that got another lot is no longer reached by the bad one, but by the new one.
    assert "WO-810" not in [w.id for w in (await facts.trace("L-4471")).work_orders]
    assert "WO-810" in [w.id for w in (await facts.trace("L-4472")).work_orders]
    lessons = await sql(pool, "SELECT text FROM lessons")
    assert lessons == [{"text": f"Case {case}: Tom chose approve and said: Good. Brandt must send new certificates."}]


async def test_an_earlier_decision_is_remembered(web, worker, pool):
    first = await open_case(web, HEAT)
    await worker.run_one()
    await decide(web, first, "reject", "First ask Brandt which bars they mean.")
    await worker.run_one()
    second = await open_case(web, "Brandt Titanium: lot L-4472 failed its test.")
    await worker.run_one()
    found = await sql(pool, "SELECT data FROM events WHERE case_id = %s AND kind = 'memory'", second)
    assert "First ask Brandt which bars" in found[0]["data"]["lessons"][0]


async def test_who_may_decide(web, worker):
    case = await open_case(web, HEAT)
    await worker.run_one()
    assert (await decide(web, case, person="priya")).status_code == 403
    become(web, "tom")
    own = (await web.post("/api/cases", json={"title": "Tom's own", "notice": LATE})).json()["id"]
    await worker.run_one()
    refused = await decide(web, own, person="tom")
    assert refused.status_code == 403 and "Somebody else" in refused.json()["detail"]
    assert (await decide(web, own, "change", "", "nadia")).status_code == 422
    assert (await decide(web, own, person="nadia")).status_code == 200
    web.cookies.clear()
    assert (await web.get(f"/api/cases/{case}")).status_code == 401
    web.cookies.set("millgraph", session_for("priya").replace("priya", "nadia"))
    assert (await web.get(f"/api/cases/{case}")).status_code == 401


async def test_two_decisions_at_once(web, worker):
    case = await open_case(web, HEAT)
    await worker.run_one()
    replies = await asyncio.gather(*(decide(web, case, verdict) for verdict in ("approve", "reject", "approve")))
    assert sorted(r.status_code for r in replies) == [200, 409, 409]


async def test_an_old_page_cant_decide_a_new_proposal(web, worker):
    case = await open_case(web, HEAT)
    await worker.run_one()
    old = (await look(web, case))["pause_id"]
    await decide(web, case, "change", "Not L-4472, please")
    await worker.run_one()
    assert (await look(web, case))["pause_id"] != old
    assert (await decide(web, case, pause=old)).status_code == 409


async def test_two_cases_want_the_same_seals(web, worker, pool):
    """Both proposals were right when a person saw them. Only one can still be right when it's carried out."""
    one, two = await open_case(web, LATE), await open_case(web, LATE)
    await worker.run_one()
    await worker.run_one()
    for case in (one, two):
        assert (await decide(web, case)).status_code == 200
    others = Worker(pool, worker.graph, worker.tools, "second")
    await asyncio.gather(worker.run_one(), others.run_one())
    ends = sorted([(await look(web, case))["status"] for case in (one, two)])
    assert ends == ["done", "handed_over"]
    assert await sql(pool, "SELECT count(DISTINCT case_id) AS n FROM actions") == [{"n": 1}]


async def test_a_worker_dies_and_another_goes_on(web, worker, pool, monkeypatch):
    case = await open_case(web, HEAT)
    dead = asyncio.create_task(worker.run_one())
    while not await sql(pool, "SELECT 1 FROM events WHERE who = 'sourcing'"):  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    dead.cancel()
    await asyncio.gather(dead, return_exceptions=True)
    second = Worker(pool, worker.graph, worker.tools, "second")
    assert not await second.run_one()  # the case is still lent to the first one
    await sql(pool, "UPDATE cases SET lease_until = now() - interval '1 second'")
    assert await second.run_one()
    assert (await look(web, case))["status"] == "approval"
    steps = await sql(pool, "SELECT who, count(*) AS n FROM events WHERE kind = 'start' GROUP BY who ORDER BY who")
    assert {s["who"]: s["n"] for s in steps} == {"impact": 1, "quality": 1, "sourcing": 2}  # finished work isn't redone


async def test_a_crash_between_the_change_and_the_graph(web, worker, graph, pool, monkeypatch):
    case = await open_case(web, HEAT)
    await worker.run_one()
    await decide(web, case)
    real, calls = actions.refresh_desk, []

    async def breaks_once(db, g):
        calls.append(1)
        if len(calls) == 2:  # the first is before the check, the second is after the commit
            raise ConnectionError("the graph is away")
        await real(db, g)

    monkeypatch.setattr(actions, "refresh_desk", breaks_once)
    await worker.run_one()
    assert (await look(web, case))["status"] == "queued" and not (await Facts(graph).lot("L-4471")).held
    await sql(pool, "UPDATE cases SET retry_at = now()")
    await worker.run_one()
    assert (await look(web, case))["status"] == "done" and (await Facts(graph).lot("L-4471")).held
    assert await sql(pool, "SELECT count(*) AS n FROM actions") == [{"n": 8}]  # and not 16


async def test_a_service_that_stays_away(web, worker, pool, monkeypatch):
    case = await open_case(web, HEAT)

    async def away(*_):
        raise ConnectionError

    monkeypatch.setattr(worker.graph, "query", away)
    for _ in range(MAX_ATTEMPTS):
        assert (await look(web, case))["status"] == "queued"
        await sql(pool, "UPDATE cases SET retry_at = now()")
        await worker.run_one()
    assert (await look(web, case))["status"] == "failed"


async def test_a_case_that_kills_every_worker_is_stopped(web, worker, pool):
    case = await open_case(web, HEAT)
    expired = "UPDATE cases SET status = 'working', attempts = %s, worker = 'x', lease_until = now() - interval '1 s'"
    await sql(pool, expired, MAX_ATTEMPTS)
    await worker.run_one()
    assert (await look(web, case))["status"] == "failed"


async def test_the_web_page_gets_every_step_once(web, worker, pool):
    case = await open_case(web, HEAT)
    await worker.run_one()
    become(web, "priya")
    everything = await sql(pool, "SELECT id FROM events WHERE case_id = %s ORDER BY id", case)
    middle = everything[len(everything) // 2]["id"]

    class Request:
        rounds = 0

        async def is_disconnected(self):
            self.rounds += 1
            return self.rounds > 1

    reply = await api.events(case, Request(), None, last_event_id=middle)  # type: ignore[arg-type]
    text = "".join([str(x) async for x in reply.body_iterator])
    assert text.count("data: ") == len([e for e in everything if e["id"] > middle])


async def test_what_the_api_refuses(web):
    become(web, "priya")
    assert (await web.post("/api/cases", data={"title": "a form", "notice": "from another site"})).status_code == 415
    assert (await web.post("/api/cases", json={"title": "x", "notice": "short"})).status_code == 422
    assert (await web.get("/api/cases/99999")).status_code == 404
    assert (await web.get("/api/graph/L-9999")).status_code == 404
    assert (await web.get("/api/graph/nonsense")).status_code == 404
