"""Two graph stores with the same three methods: a server that all the services share, and one in memory for tests and
evaluations. Both are the same engine, so a query that works in one works in the other."""

from typing import Any, Protocol

import httpx
import pyoxigraph as ox

NS = "https://millgraph.example/ns#"
ID = "https://millgraph.example/id/"
PREFIXES = f"""PREFIX mg: <{NS}>
PREFIX id: <{ID}>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""
Row = dict[str, Any]
INTEGER = "http://www.w3.org/2001/XMLSchema#integer"
BOOLEAN = "http://www.w3.org/2001/XMLSchema#boolean"


class Graph(Protocol):
    async def query(self, sparql: str) -> list[Row]: ...
    async def update(self, sparql: str) -> None: ...


def plain(value: str, datatype: str | None = None) -> Any:
    """Our ids come back short: L-4471, not the whole address."""
    if datatype == INTEGER:
        return int(value)
    if datatype == BOOLEAN:
        return value == "true"
    return value.removeprefix(ID).removeprefix(NS)


class ServerGraph:
    """Any store that speaks the SPARQL protocol: Oxigraph here, and Amazon Neptune or GraphDB elsewhere."""

    def __init__(self, url: str):
        self.http = httpx.AsyncClient(base_url=url, timeout=10)

    async def query(self, sparql: str) -> list[Row]:
        reply = await self.http.post(
            "/query",
            content=PREFIXES + sparql,
            headers={
                "Content-Type": "application/sparql-query",
                "Accept": "application/sparql-results+json",
            },
        )
        reply.raise_for_status()
        return [
            {name: plain(x["value"], x.get("datatype")) for name, x in row.items()}
            for row in reply.json()["results"]["bindings"]
        ]

    async def update(self, sparql: str) -> None:
        reply = await self.http.post(
            "/update",
            content=PREFIXES + sparql,
            headers={"Content-Type": "application/sparql-update"},
        )
        reply.raise_for_status()

    async def close(self) -> None:
        await self.http.aclose()


class MemoryGraph:
    def __init__(self) -> None:
        self.store = ox.Store()

    async def query(self, sparql: str) -> list[Row]:
        found = self.store.query(PREFIXES + sparql, use_default_graph_as_union=True)
        assert isinstance(found, ox.QuerySolutions)
        names = [v.value for v in found.variables]
        rows = []
        for solution in found:
            row = {}
            for name in names:
                if (term := solution[name]) is not None:
                    kind = term.datatype.value if isinstance(term, ox.Literal) else None
                    row[name] = plain(term.value, kind)  # type: ignore[union-attr]
            rows.append(row)
        return rows

    async def update(self, sparql: str) -> None:
        self.store.update(PREFIXES + sparql)
