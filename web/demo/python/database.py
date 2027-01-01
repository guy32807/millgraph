"""Takes the place of psycopg. The SQL goes to PostgreSQL itself, built for the browser, as it is."""

import asyncio
import json
import re
from contextlib import asynccontextmanager

import demo_host


class Error(Exception):
    pass


class Jsonb:
    def __init__(self, value):
        self.value = value


class AsyncConnection:
    """The type's name is needed, and nothing else."""

    def __class_getitem__(cls, _):
        return cls


def numbered(sql, values):
    """psycopg writes %s or %(name)s, and PostgreSQL itself $1."""
    given, used = values or (), []

    def place(match):
        name = match.group(1)
        if name is None:
            used.append(given[len(used)])
            return f"${len(used)}"
        if name not in names:
            names.append(name)
            used.append(given[name])
        return f"${names.index(name) + 1}"

    names = []
    return re.sub(r"%(?:\((\w+)\))?s", place, sql), used


class Found:
    def __init__(self, answer):
        self.rows, self.rowcount, self.description = answer["rows"], answer["count"], answer["fields"]

    async def fetchall(self):
        return self.rows

    async def fetchone(self):
        return self.rows[0] if self.rows else None


class Connection:
    async def execute(self, sql, values=None):
        text, used = numbered(sql, values)
        sent = [json.dumps(v.value, default=str) if isinstance(v, Jsonb) else v for v in used]
        try:
            return Found(json.loads(await demo_host.sql(text, json.dumps(sent, default=str))))
        except Exception as e:
            raise Error(str(e)) from None

    @asynccontextmanager
    async def transaction(self):
        await self.execute("BEGIN")
        try:
            yield
        except BaseException:
            await self.execute("ROLLBACK")
            raise
        await self.execute("COMMIT")


class AsyncConnectionPool:
    """There is one connection, so they take turns. That's also what keeps transactions apart."""

    def __init__(self, *_, **__):
        self.turn = asyncio.Lock()

    def __class_getitem__(cls, _):
        return cls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    @asynccontextmanager
    async def connection(self):
        async with self.turn:
            yield Connection()
