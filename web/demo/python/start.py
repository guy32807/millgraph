"""Starts Millgraph inside a page: its own API, worker, team, rules and policy, with stand-ins for what needs a server."""

import asyncio
import json
import sys
import types
from http.cookies import SimpleCookie
from pathlib import Path

import database
import spans
import steps
import store
import tools
from pydantic import BaseModel

import millgraph  # noqa: F401  (before the stand-ins that belong to it)

HERE = Path(__file__).parent


class Unused:
    """Something that Millgraph names, and the demo never calls."""

    def __init__(self, *_, **__):
        raise RuntimeError("This part isn't in the demo")


def module(name, **has):
    made = types.ModuleType(name)
    made.__getattr__ = lambda wanted: (
        Unused if not wanted.startswith("__") else (_ for _ in ()).throw(AttributeError(wanted))
    )
    made.__path__ = []
    for key, value in has.items():
        setattr(made, key, value)
    sys.modules[name] = made
    if "." in name:
        above, _, last = name.rpartition(".")
        setattr(sys.modules.get(above) or module(above), last, made)
    return made


module("psycopg", Error=database.Error, AsyncConnection=database.AsyncConnection)
module("psycopg.rows")
module("psycopg.types.json", Jsonb=database.Jsonb)
module("psycopg_pool", AsyncConnectionPool=database.AsyncConnectionPool)
module("langgraph.graph", StateGraph=steps.StateGraph, START=steps.START, END=steps.END)
module("langgraph.types", Command=steps.Command, Send=steps.Send, interrupt=steps.interrupt)
module("langgraph.checkpoint.memory", MemorySaver=steps.MemorySaver)
module("langgraph.checkpoint.postgres.aio", AsyncPostgresSaver=steps.SavedCases)
module("mcp", Client=tools.Client)
module("mcp.client.streamable_http")
module("mcp.server", MCPServer=tools.MCPServer)
module("mcp.server.auth.middleware.auth_context", get_access_token=tools.get_access_token)
module("mcp.server.auth.provider")
module("mcp.server.auth.settings")
module("mcp.server.mcpserver.exceptions", ToolError=tools.ToolError)
module("mcp.server.transport_security")
module("pyoxigraph", Store=store.Store, Literal=store.Literal, QuerySolutions=store.QuerySolutions)
module("pydantic_settings", BaseSettings=BaseModel, SettingsConfigDict=lambda **_: {})
module("millgraph.tracing", tracer=spans.tracer)
for name in ("uvicorn", "httpx2", "langchain.chat_models", "langchain_core.language_models", "langchain_core.messages"):
    module(name)


async def build(graph, *_):
    """The graph was read, validated and inferred by the real build before the demo was published."""
    await graph.update((HERE / "graph.ru").read_text())


async def ask_for_quotes(part, qty, _transport=None):
    """The partner's answers, without the partner's server."""
    from millgraph.sellers import Wanted, quotes

    return quotes(Wanted(part=part, qty=qty))


class NoAnswer(Exception):
    pass


module("millgraph.build", build=build)
module("millgraph.network", ask_for_quotes=ask_for_quotes, NoAnswer=NoAnswer)
module("millgraph.partner", app=lambda: None)

from fastapi.dependencies import utils  # noqa: E402

from millgraph import evals  # noqa: E402
from millgraph.api import app, the_case  # noqa: E402
from millgraph.auth import session_for  # noqa: E402
from millgraph.db import make_pool  # noqa: E402
from millgraph.graph import MemoryGraph  # noqa: E402
from millgraph.toolbox import Tools  # noqa: E402
from millgraph.worker import Worker  # noqa: E402


async def here(work, *args, **kwargs):
    """FastAPI gives short functions a thread of their own, and a page has none to give."""
    return work(*args, **kwargs)


utils.run_in_threadpool = here


class Demo:
    def __init__(self):
        self.cookies, self.open = SimpleCookie(), {}

    async def begin(self):
        app.state.pool, app.state.graph = make_pool(), MemoryGraph()
        await build(app.state.graph)
        async with app.state.pool.connection() as db:
            for run in json.loads((HERE / "eval_runs.json").read_text()):
                values = [run["at"], run["model"], run["mode"], database.Jsonb(run["results"])]
                await db.execute("INSERT INTO eval_runs (at, model, mode, results) VALUES (%s, %s, %s, %s)", values)
        self.worker = Worker(app.state.pool, app.state.graph, Tools(app.state.graph), "this page")
        self.working = asyncio.create_task(self.work())

    async def work(self):
        while True:
            busy = await self.worker.run_one()
            await spans.save(app.state.pool)
            if not busy:
                await asyncio.sleep(0.3)

    async def ask(self, method, address, body, tell=None, number=0, person=""):
        """One request to the real API. `tell` gets each piece of an answer that goes on for long."""
        path, _, query = address.partition("?")
        cookie = "; ".join(f"{m.key}={m.value}" for m in self.cookies.values())
        if person:
            cookie = f"millgraph={session_for(person)}"
        headers = {"host": "demo", "content-type": "application/json", "cookie": cookie}
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "https",
            "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
            "headers": [(k.encode(), v.encode()) for k, v in headers.items()], "server": ("demo", 443), "client": None,
        }  # fmt: skip
        sent, status, pieces = False, 500, []
        gone = self.open[number] = asyncio.Event()

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body.encode(), "more_body": False}
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                for name, value in message["headers"]:
                    if name == b"set-cookie":
                        self.cookies.load(value.decode())
            elif text := message.get("body", b"").decode():
                if tell:
                    tell(text)
                else:
                    pieces.append(text)

        try:
            await app(scope, receive, send)
        finally:
            self.open.pop(number, None)
        return json.dumps({"status": status, "text": "".join(pieces)})

    async def examples(self):
        """Two cases, so that the desk isn't empty: one is carried out, and one waits for a decision."""

        async def post(person, path, **body):
            return json.loads(
                json.loads(await self.ask("POST", f"/api{path}", json.dumps(body), person=person))["text"]
            )

        known = {s.name: s for s in evals.scenarios()}
        for name in ("never used", "turning cell down"):
            case = await post("priya", "/cases", title=name.capitalize(), notice=known[name].notice)
            while (found := await the_case(case["id"]))["status"] != "approval":  # noqa: ASYNC110
                await asyncio.sleep(0.1)
            if name == "never used":
                text = "Right. It never left the store."
                await post("tom", f"/cases/{case['id']}/reply", pause=found["pause_id"], verdict="approve", text=text)

    def leave(self, number):
        if number in self.open:
            self.open[number].set()

    async def evaluate(self):
        """Every case of the evaluation, in this page. The test compares it with the full system."""
        return json.dumps([(await evals.run(s)).model_dump(mode="json") for s in evals.scenarios()])


demo = Demo()
