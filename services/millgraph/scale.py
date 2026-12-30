"""How the trace behaves when the factory is much bigger than ours.

uv run python -m millgraph.scale 100000
"""

import asyncio
import sys
import time

from .facts import Facts
from .graph import ID, NS, MemoryGraph


async def main(lots: int) -> None:
    """Chains of five steps, as in a real factory: a lot goes into two work orders, and each makes a new lot."""
    graph, facts = MemoryGraph(), 0
    for first in range(0, lots, 10_000):
        lines = []
        for n in range(first, min(first + 10_000, lots)):
            lot, made = f"<{ID}L-{n}>", [n * 2 + 1, n * 2 + 2] if n % 1000 < 31 else []
            lines += [
                f"{lot} a <{NS}Lot> ; <{NS}ofPart> <{ID}M-164> ; <{NS}onHand> {n % 50} .",
            ]
            for m in made:
                work, base = f"<{ID}WO-{m}>", n - n % 1000
                child = base + (n % 1000) * 2 + (m - n * 2)
                lines += [
                    f"{work} a <{NS}WorkOrder> ; <{NS}makes> <{ID}C-100> ; <{NS}quantity> 1 ; <{NS}at> <{ID}WC-10> ; "
                    f'<{NS}start> "2026-01-05"^^<http://www.w3.org/2001/XMLSchema#date> ; <{NS}hours> 8 ; <{NS}state> "done" .',
                    f"{lot} <{NS}leadsTo> {work} . {work} <{NS}leadsTo> <{ID}L-{child}> .",
                ]
        await graph.update("INSERT DATA { " + "\n".join(lines) + " }")
        facts = len(graph.store)
    times, found = [], []
    for start in range(0, min(lots, 20_000), 1000):
        began = time.perf_counter()
        found = await graph.query(f"SELECT DISTINCT ?x {{ id:L-{start} mg:leadsTo+ ?x }}")
        times.append((time.perf_counter() - began) * 1000)
    times.sort()
    print(f"{lots} lots, {facts} facts. A trace that reaches {len(found)} things takes {times[len(times) // 2]:.1f} ms")
    began = time.perf_counter()
    trace = await Facts(graph).trace("L-0")
    print(f"The full answer for a person, with {len(trace.lots)} lots: {(time.perf_counter() - began) * 1000:.0f} ms")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 10_000))
