"""Takes the place of OpenTelemetry: notes how long each step took, in the same table."""

import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

current: ContextVar = ContextVar("current", default=None)
finished: list = []


class Span:
    def __init__(self, name):
        self.parent, self.name, self.id, self.data = current.get(), name, uuid.uuid4().hex[:16], {}
        self.trace = self.parent.trace if self.parent else uuid.uuid4().hex

    def set_attribute(self, name, value):
        self.data[name] = value


class Tracer:
    @contextmanager
    def start_as_current_span(self, name):
        span, start = Span(name), datetime.now(UTC)
        token = current.set(span)
        try:
            yield span
        finally:
            current.reset(token)
            parent = span.parent.id if span.parent else None
            case = span.data.get("millgraph.case")
            finished.append(
                (span.id, span.trace, parent, case, name, start, datetime.now(UTC), "UNSET", json.dumps(span.data))
            )


tracer = Tracer()


async def save(pool):
    async with pool.connection() as db:
        while finished:
            await db.execute("INSERT INTO spans VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", finished.pop(0))
