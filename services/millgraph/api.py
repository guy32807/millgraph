"""What the web page talks to. It stores and shows. The worker does the thinking.

uv run uvicorn millgraph.api:app --port 9300
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, StringConstraints

from .auth import HOURS, PEOPLE, Person, SignedIn, session_for
from .config import settings
from .db import make_pool
from .evals import PRICES, scenarios
from .facts import Facts, NotFound
from .graph import ServerGraph


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.graph = ServerGraph(settings.graph_url)
    async with make_pool() as app.state.pool:
        yield
    await app.state.graph.close()


app = FastAPI(title="Millgraph", lifespan=lifespan)
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=5000)]


class SignIn(BaseModel):
    person: str


class NewCase(BaseModel):
    title: Short
    notice: Long


class Reply(BaseModel):
    """An answer to a question, or a decision on a proposal. The pause says which one, so an old page can't decide a new
    proposal."""

    pause: str
    verdict: Literal["approve", "change", "reject"] | None = None
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


@app.middleware("http")
async def only_our_page(request: Request, call_next):
    """Another website can make a browser send a form, but not JSON with our cookie."""
    if request.method == "POST" and not request.headers.get("content-type", "").startswith("application/json"):
        return JSONResponse({"detail": "Send JSON."}, 415)
    return await call_next(request)


@app.exception_handler(NotFound)
async def not_found(_: Request, e: NotFound):
    return JSONResponse({"detail": str(e)}, 404)


@app.exception_handler(httpx.HTTPError)
async def no_graph(_: Request, e: httpx.HTTPError):
    return JSONResponse({"detail": "The knowledge graph doesn't answer. Try again in a moment."}, 503)


async def fetch(sql: str, *args: Any) -> list[dict]:
    async with app.state.pool.connection() as db:
        return await (await db.execute(sql, args)).fetchall()


async def the_case(number: int) -> dict:
    found = await fetch("SELECT * FROM cases WHERE id = %s", number)
    if not found:
        raise HTTPException(404, f"There is no case {number}.")
    return found[0]


@app.get("/healthz")
async def healthz() -> dict:
    await fetch("SELECT 1")
    await app.state.graph.query("SELECT ?x { ?x a mg:Supplier } LIMIT 1")
    return {"ok": True}


@app.get("/api/people")
async def people() -> list[Person]:
    return list(PEOPLE.values())


@app.post("/api/sign-in")
async def sign_in(body: SignIn, response: Response) -> Person:
    if body.person not in PEOPLE:
        raise HTTPException(404, "We don't know this person.")
    # On a real address, also set secure=True, so that the cookie never travels without encryption.
    response.set_cookie(
        "millgraph",
        session_for(body.person),
        max_age=HOURS * 3600,
        httponly=True,
        samesite="strict",
    )
    return PEOPLE[body.person]


@app.get("/api/me")
async def me(person: SignedIn) -> dict:
    return {**person.model_dump(), "model": settings.model, "today": settings.today}


@app.get("/api/examples")
async def examples(_: SignedIn) -> list[dict]:
    return [{"title": s.name.capitalize(), "notice": s.notice, "tests": s.tests} for s in scenarios()]


@app.get("/api/cases")
async def list_cases(_: SignedIn) -> list[dict]:
    return await fetch("SELECT id, title, status, opened_by, opened_at FROM cases ORDER BY id DESC LIMIT 100")


@app.post("/api/cases", status_code=201)
async def open_case(body: NewCase, person: SignedIn) -> dict:
    found = await fetch(
        "INSERT INTO cases (title, notice, opened_by, model) VALUES (%s, %s, %s, %s) RETURNING id",
        *(body.title, body.notice, person.name, settings.model),
    )
    return found[0]


@app.get("/api/cases/{number}")
async def one_case(number: int, _: SignedIn) -> dict:
    case = await the_case(number)
    wanted = (
        "id",
        "title",
        "notice",
        "opened_by",
        "opened_at",
        "status",
        "model",
        "pause_id",
        "pause",
        "tokens",
    )
    done = await fetch(
        "SELECT n, kind, data, done_at FROM actions WHERE case_id = %s ORDER BY n",
        number,
    )
    return {**{k: case[k] for k in wanted}, "actions": done}


@app.post("/api/cases/{number}/reply")
async def reply(number: int, body: Reply, person: SignedIn) -> dict:
    case = await the_case(number)
    if case["status"] == "approval":
        if person.role != "approver":
            raise HTTPException(403, "Only an approver can decide.")
        if person.name == case["opened_by"]:
            raise HTTPException(403, "Somebody else must decide on a case that you opened.")
        if not body.verdict:
            raise HTTPException(422, "Choose approve, change or reject.")
        if body.verdict == "change" and not body.text:
            raise HTTPException(422, "Say what should change.")
        answer: Any = {"verdict": body.verdict, "comment": body.text, "by": person.name}
        what = {
            "approve": "Approved",
            "change": "Wants a change",
            "reject": "Rejected",
        }[body.verdict]
        text = what + (f": {body.text}" if body.text else "")
    elif case["status"] == "question":
        if not body.text:
            raise HTTPException(422, "Write an answer.")
        answer, text = body.text, body.text
    else:
        raise HTTPException(409, "This case isn't waiting for anybody.")
    # The answer and the queue entry are one change. If two people answer at once, the first one counts.
    async with app.state.pool.connection() as db, db.transaction():
        done = await db.execute(
            "UPDATE cases SET status = 'queued', answer = %s, retry_at = now() "
            "WHERE id = %s AND pause_id = %s AND status IN ('question', 'approval')",
            [Jsonb(answer), number, body.pause],
        )
        if not done.rowcount:
            raise HTTPException(409, "This has changed in the meantime. Look at it again.")
        await db.execute(
            "INSERT INTO events (case_id, who, kind, text) VALUES (%s, %s, 'person', %s)",
            [number, person.name, text],
        )
    return {"ok": True}


@app.get("/api/cases/{number}/events")
async def events(
    number: int,
    request: Request,
    _: SignedIn,
    last_event_id: Annotated[int, Header()] = 0,
) -> StreamingResponse:
    """Every step of the case, as it happens. A browser that lost the connection says which step it saw last."""
    await the_case(number)

    async def stream() -> AsyncIterator[str]:
        last, quiet = last_event_id, 0
        while not await request.is_disconnected():
            rows = await fetch(
                "SELECT id, at, who, kind, text, data FROM events WHERE case_id = %s AND id > %s ORDER BY id LIMIT 200",
                *(number, last),
            )
            for row in rows:
                last = row["id"]
                yield f"id: {last}\ndata: {json.dumps(row, default=str)}\n\n"
            quiet = 0 if rows else quiet + 1
            if quiet % 30 == 29:
                yield ": still here\n\n"  # so that nothing between us closes a quiet connection
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/api/cases/{number}/trace")
async def trace_of(number: int, _: SignedIn) -> list[dict]:
    await the_case(number)
    return await fetch(
        """
        SELECT id, parent_id, trace_id, name, started_at, status, data,
          round(extract(epoch FROM ended_at - started_at)::numeric * 1000)::int AS ms
        FROM spans WHERE trace_id IN (SELECT trace_id FROM spans WHERE case_id = %s)
        ORDER BY started_at, ended_at DESC LIMIT 1000""",
        number,
    )


@app.get("/api/graph/{lot}")
async def graph_of(lot: str, _: SignedIn) -> dict:
    found = await Facts(app.state.graph).trace(lot)
    return found.model_dump(mode="json")


@app.get("/api/evals")
async def eval_runs(_: SignedIn) -> list[dict]:
    found = await fetch("SELECT * FROM eval_runs ORDER BY id DESC LIMIT 20")
    return [{**r, "price": PRICES.get(r["model"])} for r in found]
