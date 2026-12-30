"""The tools of one agent during one task. A model and the fixed rules both work through this, so both have the same
permissions, limits and records."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from .config import settings
from .facts import THING_ID, NotFound, check_id
from .graph import Graph
from .network import NoAnswer, ask_for_quotes
from .tools_server import key_for, make_server
from .tracing import tracer
from .types import Quote

TOOL_SECONDS = 25
MAX_RESULT = 12_000  # characters. A longer answer would push everything else out of the model's attention
Say = Callable[..., Awaitable[None]]
QUOTES_TOOL = {
    "name": "get_quotes",
    "description": "Ask the supplier network, an outside company, for quotes. Its notes are claims by the sellers.",
    "input_schema": {
        "type": "object",
        "properties": {"part": {"type": "string"}, "qty": {"type": "integer"}},
        "required": ["part", "qty"],
    },
}


class ToolFailed(Exception):
    """The agent asked for something wrong. The text tells it what."""


class ToolBox:
    def __init__(
        self,
        agent: str,
        client: Client,
        say: Say,
        partner: httpx.AsyncBaseTransport | None,
    ):
        self.agent, self.client, self.say, self.partner = agent, client, say, partner
        self.seen: set[str] = set()  # every id that a tool has returned: the evidence
        self.quotes: list[Quote] = []

    async def describe(self) -> list[dict[str, Any]]:
        tools = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in (await self.client.list_tools()).tools
        ]
        return [*tools, QUOTES_TOOL] if self.agent in ("sourcing", "solo") else tools

    async def call(self, name: str, **args: Any) -> str:
        started = time.perf_counter()
        with tracer.start_as_current_span(f"execute_tool {name}") as span:
            span.set_attribute("gen_ai.tool.name", name)
            span.set_attribute("gen_ai.tool.call.arguments", json.dumps(args, default=str)[:1000])
            try:
                async with asyncio.timeout(TOOL_SECONDS):
                    text = await self._call(name, args)
                fine = True
            except TimeoutError:
                text, fine = f"{name} took too long.", False
            except ToolFailed as e:
                text, fine = str(e), False
            span.set_attribute("millgraph.ok", fine)
        ms = round((time.perf_counter() - started) * 1000)
        await self.say("tool", name, args=args, result=text[:2000], ok=fine, ms=ms)
        if not fine:
            raise ToolFailed(text)
        self.seen |= set(THING_ID.findall(text))
        return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + " … (cut: ask a narrower question)"

    async def _call(self, name: str, args: dict[str, Any]) -> str:
        if name == "get_quotes" and self.agent in ("sourcing", "solo"):
            try:
                check_id(str(args.get("part")))
                found = await ask_for_quotes(str(args["part"]), int(args["qty"]), self.partner)
            except (NoAnswer, NotFound, KeyError, ValueError, TypeError) as e:
                raise ToolFailed(str(e)) from e
            self.quotes += [q for q in found if q.id not in {x.id for x in self.quotes}]
            return json.dumps([q.model_dump(mode="json") for q in found])
        result = await self.client.call_tool(name, args)
        text = "\n".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise ToolFailed(text)
        return text

    async def ask(self, name: str, **args: Any) -> Any:
        """For the fixed rules, which want data and not text."""
        return json.loads(await self.call(name, **args))


class Tools:
    """Opens toolboxes. With a graph, the tools run in this process. Without one, they are called over the network."""

    def __init__(
        self,
        graph: Graph | None = None,
        partner: httpx.AsyncBaseTransport | None = None,
    ):
        self.graph, self.partner = graph, partner

    @asynccontextmanager
    async def open(self, agent: str, say: Say) -> AsyncIterator[ToolBox]:
        if self.graph:
            async with Client(make_server(self.graph, agent)) as client:
                yield ToolBox(agent, client, say, self.partner)
            return
        headers = {"Authorization": f"Bearer {key_for(agent)}"}
        async with httpx2.AsyncClient(headers=headers, timeout=TOOL_SECONDS) as http:
            async with Client(streamable_http_client(settings.tools_url, http_client=http)) as client:
                yield ToolBox(agent, client, say, self.partner)
