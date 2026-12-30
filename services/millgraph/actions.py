"""Carries out what a person approved. The database is the record. The graph gets a copy, which can always be made
again.

    uv run python -m millgraph.actions    # after the graph was built anew: put the desk's decisions back
"""

import asyncio

from psycopg.types.json import Jsonb

from . import policy
from .config import settings
from .db import Db, Pool, make_pool
from .facts import DESK, Facts, Need, check_id
from .graph import Graph, ServerGraph
from .types import Action, Event, Proposal, Quote

ONE_AT_A_TIME = 4712


async def refresh_desk(db: Db, graph: Graph) -> None:
    """Writes the desk's own graph from the table, all of it. So it doesn't matter if this runs twice, or if it was
    missed before."""
    rows = await (await db.execute("SELECT id, case_id, kind, data FROM actions ORDER BY id")).fetchall()
    facts, replaced = [], []
    for r in rows:
        a, me = r["data"], f"id:desk-{r['id']}"
        if r["kind"] == "hold_lot":
            facts.append(f"{check_id(a['lot'])} mg:heldBy id:case-{r['case_id']} .")
        elif r["kind"] == "move":
            facts.append(
                f'{check_id(a["work_order"])} mg:movedTo {check_id(a["center"])} ; mg:movedStart "{a["start"]}"^^xsd:date .'
            )
        elif r["kind"] in ("use_lot", "buy"):
            wo, old = check_id(a["work_order"]), check_id(a["instead_of"])
            source = check_id(a["lot"]) if r["kind"] == "use_lot" else f"id:PO-{5000 + r['id']}"
            if r["kind"] == "buy":
                facts.append(
                    f"{source} a mg:PurchaseOrder, mg:Supply ; mg:ofPart {check_id(a['part'])} ; mg:suppliedBy {check_id(a['supplier'])} ; "
                    f'mg:quantity {a["qty"]} ; mg:due "{a["arrives"]}"^^xsd:date .'
                )
            facts.append(
                f"{me} a mg:Use ; mg:by {wo} ; mg:from {source} ; mg:quantity {a['qty']} ; mg:insteadOf id:{a['use']} ."
            )
            facts.append(f"{source} mg:usedIn {wo} ; mg:leadsTo {wo} .")
            replaced.append(f"({old} {wo})")
    # A work order that takes another lot is no longer reached by a fault in the first one.
    await graph.update(f"""
      DROP SILENT GRAPH <{DESK}> ;
      INSERT DATA {{ GRAPH <{DESK}> {{ {" ".join(facts)} }} }} ;
      DELETE {{ GRAPH ?g {{ ?old ?step ?wo }} }} WHERE {{
        VALUES (?old ?wo) {{ {" ".join(replaced)} }} VALUES ?step {{ mg:usedIn mg:leadsTo }}
        GRAPH ?g {{ ?old ?step ?wo }} }}""")


def record(action: Action, needs: list[Need], quotes: list[Quote]) -> dict:
    data = action.model_dump(mode="json", exclude_none=True)
    if action.kind in ("use_lot", "buy"):
        data["use"] = next(n.use for n in needs if (n.work_order, n.source) == (action.work_order, action.instead_of))
    if action.kind == "buy":
        quote = next(q for q in quotes if q.id == action.quote)
        data |= quote.model_dump(mode="json", include={"part", "supplier", "arrives", "price_each"})
    return data


async def apply(
    pool: Pool,
    graph: Graph,
    case: int,
    event: Event,
    proposal: Proposal,
    quotes: list[Quote],
) -> list[str]:
    """Returns what has become wrong since the approval. Then nothing is changed."""
    async with pool.connection() as db, db.transaction():
        # Two cases may want the same lot. The second waits here, and then sees that it's gone.
        await db.execute("SELECT pg_advisory_xact_lock(%s)", [ONE_AT_A_TIME])
        if not await (await db.execute("SELECT 1 FROM actions WHERE case_id = %s", [case])).fetchone():
            await refresh_desk(db, graph)
            facts = Facts(graph)
            if problems := await policy.check(facts, event, proposal, quotes, settings.today):
                return problems
            needs = (await policy.situation(facts, event)).needs
            for n, action in enumerate(proposal.actions, 1):
                await db.execute(
                    "INSERT INTO actions (case_id, n, kind, data) VALUES (%s, %s, %s, %s)",
                    [case, n, action.kind, Jsonb(record(action, needs, quotes))],
                )
    async with pool.connection() as db, db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(%s)", [ONE_AT_A_TIME])
        await refresh_desk(db, graph)
    return []


async def main() -> None:
    graph = ServerGraph(settings.graph_url)
    async with make_pool(size=1) as pool, pool.connection() as db:
        await refresh_desk(db, graph)
    await graph.close()


if __name__ == "__main__":
    asyncio.run(main())
