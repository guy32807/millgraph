"""Takes cases from the queue and works on them. Any number of workers can run.

uv run python -m millgraph.worker
"""

import asyncio
import contextlib
import logging
import os
import signal
import socket
from typing import Any

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg.types.json import Jsonb

from . import actions, memory, tracing
from .config import settings
from .db import Pool, make_pool
from .facts import Facts
from .graph import Graph, ServerGraph
from .team import Setup, build_team
from .toolbox import Tools
from .types import Event, Proposal, Quote

log = logging.getLogger("millgraph.worker")
LEASE = 30  # seconds
MAX_ATTEMPTS = 5


class Worker:
    def __init__(self, pool: Pool, graph: Graph, tools: Tools | None = None, name: str = ""):
        self.pool, self.graph, self.tools = pool, graph, tools or Tools()
        self.name = name or f"{socket.gethostname()}-{os.getpid()}"

    async def claim(self) -> dict | None:
        async with self.pool.connection() as db:
            found = await db.execute(
                """
                UPDATE cases SET status = 'working', worker = %s, lease_until = now() + make_interval(secs => %s),
                  attempts = attempts + 1
                WHERE id = (
                  SELECT id FROM cases
                  WHERE retry_at <= now() AND (status = 'queued' OR (status = 'working' AND lease_until < now()))
                  ORDER BY retry_at, id LIMIT 1 FOR UPDATE SKIP LOCKED)
                RETURNING *""",
                [self.name, LEASE],
            )
            return await found.fetchone()

    async def keep(self, case: int, work: asyncio.Task) -> None:
        """Renews the loan. If somebody else has the case now, this worker must stop."""
        while True:
            await asyncio.sleep(LEASE / 3)
            async with self.pool.connection() as db:
                mine = await db.execute(
                    "UPDATE cases SET lease_until = now() + make_interval(secs => %s) "
                    "WHERE id = %s AND worker = %s AND status = 'working'",
                    [LEASE, case, self.name],
                )
                if not mine.rowcount:
                    work.cancel()
                    return

    async def run_one(self) -> bool:
        case = await self.claim()
        if not case:
            return False
        if case["attempts"] > MAX_ATTEMPTS:  # every worker that took it has died
            await self.failed(case, RuntimeError("too many attempts"))
            return True
        work = asyncio.create_task(self.work_on(case))
        keeper = asyncio.create_task(self.keep(case["id"], work))
        try:
            await work
        except asyncio.CancelledError:
            if not work.cancelled():
                raise
            log.warning("Case %s belongs to another worker now", case["id"])
        except Exception as e:
            log.exception("Case %s stopped", case["id"])
            await self.failed(case, e)
        finally:
            keeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keeper
        return True

    def setup(self, case: dict) -> Setup:
        number, facts = case["id"], Facts(self.graph)

        async def say(who: str, kind: str, text: str, **data: Any) -> None:
            async with self.pool.connection() as db:
                await db.execute(
                    "INSERT INTO events (case_id, who, kind, text, data) VALUES (%s, %s, %s, %s, %s)",
                    [number, who, kind, text, Jsonb(data)],
                )

        async def apply(event: Event, proposal: Proposal, quotes: list[Quote]) -> list[str]:
            return await actions.apply(self.pool, self.graph, number, event, proposal, quotes)

        async def recall(event: Event) -> list[str]:
            return await memory.recall(self.pool, facts, event)

        async def learn(event: Event, decision: dict) -> None:
            await memory.learn(self.pool, facts, number, event, decision)

        return Setup(
            facts,
            self.tools,
            say,
            settings.today,
            settings.case_tokens,
            case["model"],
            apply=apply,
            recall=recall,
            learn=learn,
        )

    async def work_on(self, case: dict) -> None:
        number = case["id"]
        config: Any = {
            "configurable": {"thread_id": str(number)},
            "recursion_limit": 60,
        }
        with tracing.tracer.start_as_current_span("case") as span:
            span.set_attribute("millgraph.case", number)
            team = build_team(self.setup(case), AsyncPostgresSaver(self.pool))  # type: ignore[arg-type]
            before = await team.aget_state(config)
            if before.interrupts and case["answer"] is not None and before.interrupts[0].id == case["pause_id"]:
                await team.ainvoke(Command(resume=case["answer"]), config, durability="sync")
            elif not before.values:
                await team.ainvoke({"notice": case["notice"]}, config, durability="sync")
            elif before.next and not before.interrupts:
                await team.ainvoke(None, config, durability="sync")  # a worker died: go on from the last saved step
            after = await team.aget_state(config)
        await self.save(number, after)

    async def save(self, number: int, after: Any) -> None:
        pause = after.interrupts[0] if after.interrupts else None
        async with self.pool.connection() as db:
            await db.execute(
                "UPDATE cases SET status = %s, pause_id = %s, pause = %s, answer = NULL, worker = NULL, "
                "lease_until = NULL, attempts = 0, tokens = %s WHERE id = %s AND worker = %s",
                [
                    pause.value["kind"] if pause else after.values["outcome"],
                    pause.id if pause else None,
                    Jsonb(pause.value) if pause else None,
                    after.values.get("used", 0),
                    number,
                    self.name,
                ],
            )

    async def failed(self, case: dict, error: Exception) -> None:
        """A service may be away for a moment, so the case is tried again, later each time."""
        last = case["attempts"] >= MAX_ATTEMPTS
        async with self.pool.connection() as db:
            await db.execute(
                "UPDATE cases SET status = CASE WHEN %(last)s THEN 'failed' ELSE 'queued' END, worker = NULL, "
                "lease_until = NULL, retry_at = now() + make_interval(secs => %(wait)s), "
                "pause_id = CASE WHEN %(last)s THEN NULL ELSE pause_id END, "
                "answer = CASE WHEN %(last)s THEN NULL ELSE answer END "
                "WHERE id = %(id)s AND worker = %(me)s",
                {
                    "last": last,
                    "wait": 2 ** case["attempts"],
                    "id": case["id"],
                    "me": self.name,
                },
            )
            text = "This case has stopped" if last else "A service didn't answer. The case will be tried again"
            await db.execute(
                "INSERT INTO events (case_id, who, kind, text, data) VALUES (%s, 'desk', 'trouble', %s, %s)",
                [case["id"], text, Jsonb({"error": type(error).__name__})],
            )


async def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    provider, stop = tracing.start("worker"), asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    graph = ServerGraph(settings.graph_url)
    async with make_pool() as pool:
        worker = Worker(pool, graph)
        async with pool.connection() as db:
            await actions.refresh_desk(db, graph)
        print(f"worker: ready, with {settings.model or 'the fixed rules'}", flush=True)
        while not stop.is_set():
            try:
                busy = await worker.run_one()
            except psycopg.Error:
                log.exception("The database didn't answer")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), 0.5)
    provider.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
