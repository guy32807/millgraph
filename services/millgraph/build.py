"""Builds the knowledge graph: read, validate, infer, publish. Nothing is published if the validation fails.

uv run python -m millgraph.build
"""

import asyncio
from functools import lru_cache
from pathlib import Path

import owlrl
import pyshacl
from rdflib import Dataset
from rdflib.graph import Graph as RdfGraph
from rdflib.namespace import OWL

from .config import settings
from .graph import NS, Graph, ServerGraph
from .sources import SOURCE, Sources, read

HERE = Path(__file__).parent


class BadData(Exception):
    pass


def infer(data: Dataset) -> int:
    """Adds what follows from the ontology, in a graph of its own. A person can always see what was said, and what
    was only concluded."""
    everything = RdfGraph()
    everything += ((s, p, o) for s, p, o, _ in data.quads())
    known = set(everything)
    everything.parse(HERE / "ontology.ttl")
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(everything)
    # Two names for one supplier would give every answer twice. The facts move to our name, and the other stays a name.
    other_names = {s for s, _, _, _ in data.quads((None, OWL.sameAs, None, None))}
    ours = data.graph(SOURCE["inferred"])
    for s, p, o in everything:
        if s in other_names or o in other_names:
            continue
        # The reasoner also concludes that everything equals itself, and more of that kind. We keep what is about us.
        if (s, p, o) not in known and s != o and NS in f"{p}{o}" and str(s).startswith(NS.replace("/ns#", "/id/")):
            ours.add((s, p, o))
    return len(ours)


def validate(data: Dataset) -> None:
    """Before the inference, not after. A work order that uses a lot which doesn't exist is a mistake. But the ontology
    says that whatever is used is a supply, so the inference would turn the mistake into a supply."""
    everything = RdfGraph()
    everything += ((s, p, o) for s, p, o, _ in data.quads())
    fine, report, _ = pyshacl.validate(
        everything, shacl_graph=str(HERE / "shapes.ttl"), ont_graph=str(HERE / "ontology.ttl")
    )
    if not fine:
        lines = report.query(  # type: ignore[union-attr]
            "PREFIX sh: <http://www.w3.org/ns/shacl#> "
            "SELECT ?node ?message { ?r sh:focusNode ?node ; sh:resultMessage ?message } ORDER BY ?node"
        )
        raise BadData("\n".join(f"{str(node).rsplit('/', 1)[-1]}: {message}" for node, message in lines))  # type: ignore[misc]


async def publish(graph: Graph, data: Dataset) -> None:
    """One request, so readers see the old graph or the new one, and never half of each. What the desk decided is in
    a graph of its own, and stays."""
    parts = []
    for source in ("erp", "mes", "qms", "inferred"):
        g = data.graph(SOURCE[source])
        triples = "\n".join(line for line in g.serialize(format="nt").splitlines() if line)
        parts.append(
            f"DROP SILENT GRAPH <{SOURCE[source]}> ;\nINSERT DATA {{ GRAPH <{SOURCE[source]}> {{\n{triples}\n}} }}"
        )
    await graph.update(" ;\n".join(parts))


@lru_cache
def prepare(folder: Path) -> Sources:
    found = read(folder)
    validate(found.data)
    infer(found.data)
    return found


async def build(graph: Graph, folder: Path = settings.data) -> Sources:
    found = prepare(folder)
    await publish(graph, found.data)
    return found


async def main() -> None:
    graph = ServerGraph(settings.graph_url)
    try:
        found = await build(graph)
    except BadData as e:
        raise SystemExit(f"Not published. The data breaks these rules:\n{e}") from None
    finally:
        await graph.close()
    concluded = len(found.data.graph(SOURCE["inferred"]))
    said = sum(len(found.data.graph(SOURCE[s])) for s in ("erp", "mes", "qms"))
    print(f"graph: {said} facts from 3 systems, and {concluded} concluded from them")
    for vendor in found.unmatched:
        print(f"graph: nobody has matched {vendor} to a supplier yet")


if __name__ == "__main__":
    asyncio.run(main())
