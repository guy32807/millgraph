"""The connection pool, and the migrations.

uv run python -m millgraph.db
"""

import asyncio
from pathlib import Path
from typing import Any

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from .config import settings

Db = psycopg.AsyncConnection[DictRow]
Pool = AsyncConnectionPool[Db]


def make_pool(url: str | None = None, size: int = 8) -> Pool:
    options: dict[str, Any] = {"row_factory": dict_row, "autocommit": True}
    return AsyncConnectionPool(
        url or settings.database_url,
        min_size=1,
        max_size=size,
        kwargs=options,
        open=False,
    )


async def migrate(url: str | None = None) -> list[str]:
    done = []
    async with await psycopg.AsyncConnection.connect(url or settings.database_url, autocommit=True) as db:
        await db.execute("SELECT pg_advisory_lock(4711)")  # two starts at once must not both migrate
        await db.execute("CREATE TABLE IF NOT EXISTS migrations (name text PRIMARY KEY)")
        known = {r[0] for r in await (await db.execute("SELECT name FROM migrations")).fetchall()}
        for file in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            if file.name not in known:
                async with db.transaction():
                    await db.execute(file.read_text())  # type: ignore[arg-type]
                    await db.execute("INSERT INTO migrations VALUES (%s)", [file.name])
                done.append(file.name)
    async with AsyncPostgresSaver.from_conn_string(url or settings.database_url) as saver:
        await saver.setup()  # LangGraph's own tables, where it keeps the state of every case
    return done


if __name__ == "__main__":
    print("database:", ", ".join(asyncio.run(migrate())) or "nothing new")
