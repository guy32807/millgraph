"""Prints the finished graph as one SPARQL update, for the demo that runs in a browser.

uv run python -m millgraph.export
"""

import asyncio

from .build import build


class Printer:
    async def query(self, sparql: str) -> list:
        return []

    async def update(self, sparql: str) -> None:
        print(sparql)


if __name__ == "__main__":
    asyncio.run(build(Printer()))
