"""Search that starts in the graph.

Ordinary search asks which text looks similar. Here the graph first says which documents are about these things, or
about something next to them. Only then do the words decide the order.
"""

import math
import re
from collections import Counter

from pydantic import BaseModel

from .facts import check_id
from .graph import Graph

SMALL_WORDS = {
    "the",
    "a",
    "an",
    "of",
    "to",
    "and",
    "or",
    "is",
    "in",
    "for",
    "it",
    "this",
    "that",
    "was",
    "are",
    "be",
    "may",
}


class Passage(BaseModel):
    id: str
    title: str
    text: str
    about: list[str]


def words(text: str) -> list[str]:
    found = re.findall(r"[a-z0-9]+", text.lower())
    return [w.removesuffix("s") if len(w) > 3 else w for w in found if w not in SMALL_WORDS]


async def search(graph: Graph, question: str, about: list[str], limit: int = 3) -> list[Passage]:
    near = ""
    if about:
        things = " ".join(check_id(x) for x in about)
        # The thing itself, its part, its supplier, or a part that its part is made of.
        near = f"""VALUES ?thing {{ {things} }}
          ?thing (mg:ofPart|mg:makes|mg:suppliedBy|mg:contains|mg:at)* ?topic . ?id mg:about ?topic ."""
    rows = await graph.query(f"""
      SELECT DISTINCT ?id ?title ?text ?topics {{
        ?id a mg:Document ; rdfs:label ?title ; mg:text ?text . {near}
        {{ SELECT ?id (GROUP_CONCAT(DISTINCT STR(?t); separator=" ") AS ?topics) {{ ?id mg:about ?t }} GROUP BY ?id }}
      }} ORDER BY ?id""")
    texts = {r["id"]: Counter(words(f"{r['title']} {r['text']}")) for r in rows}
    asked = set(words(question))

    def score(doc: str) -> float:
        """Rare words count more, and the tenth use of a word counts little."""
        total = 0.0
        for word in asked:
            holding = sum(word in t for t in texts.values())
            if n := texts[doc][word]:
                total += math.log(1 + len(texts) / holding) * n / (n + 1)
        return total

    ranked = sorted(rows, key=lambda r: -score(r["id"]))[:limit]
    return [
        Passage(
            id=r["id"],
            title=r["title"],
            text=r["text"],
            about=[t.rsplit("/", 1)[-1] for t in r["topics"].split()],
        )
        for r in ranked
        if near or score(r["id"]) > 0
    ]
