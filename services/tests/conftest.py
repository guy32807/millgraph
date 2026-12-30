"""Unit tests use a factory in memory. The tests about cases use a real PostgreSQL, in a database of their own:

docker compose up -d --wait postgres
"""

from datetime import date

import httpx
import psycopg
import pytest
from langchain_core.messages import AIMessage

from millgraph import partner
from millgraph.build import build
from millgraph.config import settings
from millgraph.db import make_pool, migrate
from millgraph.facts import Facts
from millgraph.graph import MemoryGraph
from millgraph.team import Setup
from millgraph.toolbox import Tools

TODAY = date(2027, 1, 11)


@pytest.fixture
async def graph():
    g = MemoryGraph()
    await build(g)
    return g


@pytest.fixture
def facts(graph):
    return Facts(graph)


@pytest.fixture
def tools(graph):
    return Tools(graph, httpx.ASGITransport(partner.app()))


@pytest.fixture
def steps():
    return []


@pytest.fixture
def setup(facts, tools, steps):
    async def say(who, kind, text, **data):
        steps.append((who, kind, text, data))

    return Setup(facts, tools, say, TODAY, 200_000)


class Script:
    """Plays a model. Each agent has its own list of answers, and is recognised by the first words of its role."""

    def __init__(self, **answers):
        self.answers = answers
        self.heard = []

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        role = messages[0].content.split("call finish.\n\n")[1]
        starts = {
            "You read a notice": "intake",
            "You lead": "lead",
            "You find how far": "impact",
            "Call certificates": "quality",
            "You find parts": "sourcing",
            "You find a place": "scheduling",
            "You write": "writer",
            "You work alone": "solo",
        }
        who = next(name for start, name in starts.items() if role.startswith(start))
        self.heard.append((who, messages[-1].content))
        answer = self.answers[who].pop(0) if self.answers.get(who) else RuntimeError("nothing left to say")
        if isinstance(answer, Exception):
            raise answer
        calls = [{"name": name, "args": args, "id": f"c{len(self.heard)}-{i}"} for i, (name, args) in enumerate(answer)]
        usage = {"input_tokens": 90, "output_tokens": 10, "total_tokens": 100}
        return AIMessage("", tool_calls=calls, usage_metadata=usage)


@pytest.fixture
async def pool():
    server, _, name = settings.database_url.rpartition("/")
    test = f"{name}_test"
    try:
        db = await psycopg.AsyncConnection.connect(settings.database_url, autocommit=True, connect_timeout=2)
    except psycopg.OperationalError:
        pytest.fail("These tests need PostgreSQL: docker compose up -d --wait postgres")
    async with db:
        await db.execute(f"DROP DATABASE IF EXISTS {test} WITH (FORCE)")
        await db.execute(f"CREATE DATABASE {test}")
    await migrate(f"{server}/{test}")
    async with make_pool(f"{server}/{test}") as p:
        yield p
