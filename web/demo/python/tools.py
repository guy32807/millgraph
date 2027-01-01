"""Takes the place of the MCP library when client and server are in one process. Which agent may use which tool is
decided in Millgraph's own tools_server.py."""

import inspect
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError, create_model


class ToolError(Exception):
    pass


@dataclass
class Text:
    text: str


@dataclass
class Result:
    content: list[Text]
    is_error: bool = False


@dataclass
class Tool:
    name: str
    description: str
    shape: Any
    work: Any
    input_schema: dict = field(default_factory=dict)


class MCPServer:
    def __init__(self, name, instructions="", **_):
        self.name, self.tools = name, {}

    def tool(self, structured_output=False):
        def add(work):
            fields = {n: (p.annotation, ...) for n, p in inspect.signature(work).parameters.items()}
            shape = create_model(f"{work.__name__}Arguments", **fields)
            self.tools[work.__name__] = Tool(work.__name__, work.__doc__, shape, work, shape.model_json_schema())
            return work

        return add

    async def list_tools(self):
        return list(self.tools.values())

    async def call_tool(self, name, arguments):
        try:
            args = self.tools[name].shape.model_validate(arguments)
            return await self.tools[name].work(**{n: getattr(args, n) for n in arguments})
        except (ToolError, ValidationError) as e:
            raise ToolError(f"Error executing tool {name}: {e}") from None


class Client:
    def __init__(self, server):
        self.server = server

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def call_tool(self, name, arguments):
        try:
            return Result([Text(await self.server.call_tool(name, arguments))])
        except ToolError as e:
            return Result([Text(str(e))], is_error=True)


def get_access_token():
    return None
