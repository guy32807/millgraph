"""The knowledge graph as MCP tools. Any agent that speaks the protocol can use it, whoever wrote the agent.

Every tool only reads. Each agent has its own key, and the server decides what that agent may see and call. An
agent that is tricked into asking for more is refused here, outside of its reach.

    uv run python -m millgraph.tools_server
"""

import hashlib
import hmac
import json
from datetime import date
from typing import Any

import uvicorn
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, BaseModel

from . import documents
from .config import settings
from .facts import Facts, NotFound
from .graph import Graph, ServerGraph

MAY_USE = {
    "intake": {"find", "look_up", "deliveries"},
    "impact": {"trace", "needs", "work_at"},
    "quality": {"certificates", "stock", "search_documents"},
    "sourcing": {"needs", "stock", "alternates", "search_documents"},
    "scheduling": {"work_at", "center_options", "search_documents"},
}
MAY_USE["solo"] = set().union(*MAY_USE.values())  # one agent with everything, for the comparison in the evaluations


def key_for(agent: str) -> str:
    return f"{agent}.{hmac.new(settings.secret.encode(), agent.encode(), hashlib.sha256).hexdigest()}"


class Keys:
    async def verify_token(self, token: str) -> AccessToken | None:
        agent = token.split(".")[0]
        if agent not in MAY_USE or not hmac.compare_digest(token.encode(), key_for(agent).encode()):
            return None
        return AccessToken(token=token, client_id=agent, scopes=sorted(MAY_USE[agent]))


class GraphTools(MCPServer):
    """`agent` is for calls inside one process, such as the tests. Over HTTP, the key says who is calling."""

    def __init__(self, agent: str | None = None, **options: Any):
        super().__init__(
            "millgraph",
            instructions="Read-only questions about lots, work and orders.",
            **options,
        )
        self.agent = agent

    def allowed(self) -> set[str]:
        token = get_access_token()
        return MAY_USE.get(token.client_id if token else self.agent or "", set())

    async def list_tools(self):
        return [t for t in await super().list_tools() if t.name in self.allowed()]

    async def call_tool(self, name: str, *args: Any, **kwargs: Any):
        if name not in self.allowed():
            raise ToolError(f"You may not use {name}.")
        return await super().call_tool(name, *args, **kwargs)


def as_json(found: Any) -> str:
    def small(x: Any) -> Any:
        return x.model_dump(mode="json", exclude_none=True) if isinstance(x, BaseModel) else x

    return json.dumps(
        [small(x) for x in found] if isinstance(found, list) else small(found),
        default=str,
    )


def make_server(graph: Graph, agent: str | None = None, **options: Any) -> GraphTools:
    server, facts = GraphTools(agent, **options), Facts(graph)

    def tool(question):
        """Turns "not found" into an answer that the agent can act on, instead of a failure."""

        async def ask(**kwargs: Any) -> str:
            try:
                return as_json(await question(**kwargs))
            except NotFound as e:
                raise ToolError(str(e)) from None

        ask.__name__, ask.__doc__ = question.__name__, question.__doc__
        ask.__signature__ = signature_of(question)  # type: ignore[attr-defined]
        ask.__annotations__ = {**question.__annotations__, "return": str}
        server.tool(structured_output=False)(ask)

    async def find(text: str):
        """Find the ids of suppliers, lots, purchase orders, work centers or parts by words of their name. The best match
        comes first."""
        return await facts.find(text)

    async def look_up(thing: str):
        """What is known directly about one id, such as the promised day of a purchase order."""
        return await facts.look_up(thing)

    async def deliveries(supplier: str, first: date, last: date):
        """Lots that one supplier delivered between two days. Use it when a notice gives a date but no lot number. The
        supplier is an id such as S-10, and find gives it."""
        return await facts.deliveries(supplier, first, last)

    async def trace(lot: str):
        """Everything that a fault in this lot can reach: lots made from it, work orders, and customer orders."""
        return await facts.trace(lot)

    async def needs(source: str):
        """Planned work orders that still take parts from this lot or purchase order, with quantity and first day."""
        return await facts.needs(source)

    async def work_at(center: str, until: date):
        """Planned work orders at this work center that start before the given day."""
        return await facts.work_at(center, until)

    async def certificates(lot: str):
        """The test certificates of one lot."""
        return await facts.certificates(lot)

    async def stock(part: str):
        """All lots of a part, with what is free, whether it is certified, and whether it is on hold."""
        return await facts.stock(part)

    async def alternates(part: str):
        """Parts that are approved instead of this one. Each approval counts for one programme only."""
        return await facts.alternates(part)

    async def center_options(work_order: str, closed: str, until: date):
        """Where and when a work order could run, while one work center is closed until the given day."""
        return await facts.center_options(work_order, closed, until)

    async def search_documents(question: str, about: list[str]):
        """Search procedures and approvals. `about` holds ids, and narrows the search to what is connected to them."""
        return await documents.search(graph, question, about)

    for question in (
        find, look_up, deliveries, trace, needs, work_at, certificates, stock, alternates, center_options,
        search_documents,
    ):  # fmt: skip
        tool(question)
    return server


def signature_of(question):
    import inspect

    return inspect.signature(question).replace(return_annotation=str)


def app():
    address = AnyHttpUrl(settings.tools_url)
    server = make_server(
        ServerGraph(settings.graph_url),
        token_verifier=Keys(),
        # In a company, its identity provider issues these keys, and this address points there.
        # These keys are made for this server alone, so there is no other one that they could be meant for.
        auth=AuthSettings(
            issuer_url=address, resource_server_url=address, required_scopes=[], validate_token_resource=False
        ),
    )
    # The service is only reachable inside our own network, and every call needs a key.
    return server.streamable_http_app(
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


if __name__ == "__main__":
    uvicorn.run(app(), host="0.0.0.0", port=9302, log_level="warning")
