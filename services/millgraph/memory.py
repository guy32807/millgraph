"""What the desk remembers from earlier cases.

Only the words of people are kept, never the conclusions of a model. A wrong conclusion that is remembered comes back
as a fact, and soon nobody knows where it came from.
"""

from .db import Pool
from .facts import Facts
from .types import Event


async def topics(facts: Facts, event: Event) -> list[str]:
    """What a case is about, in general: not the lot, but its part and its supplier."""
    if event.kind == "center_down":
        return event.subjects
    found = []
    for subject in event.subjects:
        about = await facts.graph.query(
            f"SELECT ?part ?supplier {{ id:{subject} mg:ofPart ?part . OPTIONAL {{ id:{subject} mg:suppliedBy ?supplier }} }}"
        )
        found += [value for row in about for value in row.values()]
    return list(dict.fromkeys(found))


async def learn(pool: Pool, facts: Facts, case: int, event: Event, decision: dict) -> None:
    if not decision["comment"].strip():
        return
    text = f"Case {case}: {decision['by']} chose {decision['verdict']} and said: {decision['comment']}"
    async with pool.connection() as db:
        await db.execute(
            "INSERT INTO lessons VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
            [case, event.kind, await topics(facts, event), text],
        )


async def recall(pool: Pool, facts: Facts, event: Event) -> list[str]:
    async with pool.connection() as db:
        found = await db.execute(
            "SELECT text FROM lessons WHERE kind = %s AND about && %s ORDER BY case_id DESC LIMIT 3",
            [event.kind, await topics(facts, event)],
        )
        return [r["text"] for r in await found.fetchall()]
