"""The same facts and the same questions in Neo4j, to see what changes and what doesn't.

docker compose --profile compare up -d --wait neo4j
uv run python -m millgraph.compare_neo4j
"""

import asyncio

from neo4j import AsyncGraphDatabase, AsyncManagedTransaction

from .config import settings
from .facts import Facts
from .graph import MemoryGraph
from .sources import rows

FOLDER = settings.data
LOAD = [
    ("erp/lots.csv", "MERGE (l:Lot {id: r.lot}) SET l.part = r.part, l.onHand = toInteger(r.on_hand)"),
    ("erp/purchases.csv", "MERGE (:PurchaseOrder {id: r.po, part: r.part})"),
    ("erp/orders.csv", "MERGE (:Order {id: r.order, customer: r.customer, state: r.status})"),
    ("mes/work_orders.csv", "MERGE (:WorkOrder {id: r.id, makes: r.part, state: r.state, start: date(r.start)})"),
    (
        "mes/work_orders.csv",
        "WITH r WHERE r.made_lot <> '' MATCH (w:WorkOrder {id: r.id}) "
        "MERGE (l:Lot {id: r.made_lot}) SET l.part = r.part, l.onHand = toInteger(r.made_on_hand) "
        "MERGE (w)-[:PRODUCED]->(l)",
    ),
    ("mes/work_orders.csv", "MATCH (w:WorkOrder {id: r.id}), (o:Order {id: r.order}) MERGE (w)-[:DELIVERS]->(o)"),
    # The quantity lives on the relationship. RDF needed a node of its own for that: the Use.
    (
        "mes/uses.csv",
        "MATCH (s {id: r.source}), (w:WorkOrder {id: r.work_order}) MERGE (s)-[u:USED_IN]->(w) SET u.qty = toInteger(r.qty)",
    ),
]
TRACE = """
MATCH (start:Lot {id: $lot})-[:USED_IN|PRODUCED|DELIVERS*1..]->(x)
RETURN DISTINCT x.id AS id ORDER BY id"""
NEEDS = """
MATCH (:Lot {id: $lot})-[u:USED_IN]->(w:WorkOrder {state: 'planned'})
RETURN w.id AS id, u.qty AS qty ORDER BY w.start, id"""


async def main() -> None:
    from .build import build  # the graph that we compare with

    memory = MemoryGraph()
    await build(memory)
    facts = Facts(memory)
    async with (
        AsyncGraphDatabase.driver("bolt://localhost:7344", auth=("neo4j", "practice-only")) as driver,
        driver.session() as session,
    ):

        async def load(tx: AsyncManagedTransaction) -> None:
            await tx.run("MATCH (n) DETACH DELETE n")
            for file, cypher in LOAD:
                await tx.run(f"UNWIND $rows AS r {cypher}", rows=list(rows(FOLDER / file)))  # type: ignore[arg-type]

        await session.execute_write(load)
        for lot in ("L-4471", "L-4501", "L-4521"):
            theirs = [r["id"] async for r in await session.run(TRACE, lot=lot)]
            ours = await memory.query(f"SELECT DISTINCT ?x {{ id:{lot} mg:leadsTo+ ?x }} ORDER BY ?x")
            needs = [(r["id"], r["qty"]) async for r in await session.run(NEEDS, lot=lot)]
            same = theirs == [r["x"] for r in ours] and needs == [(n.work_order, n.qty) for n in await facts.needs(lot)]
            print(f"{lot}: {len(theirs)} things reached, {len(needs)} needs. {'Same answers' if same else 'DIFFERENT'}")
            if not same:
                raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
