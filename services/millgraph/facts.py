"""The questions the desk asks the graph. The agents' tools, the policy and the web page all use these, so they can't
disagree about what is true."""

import math
import re
from datetime import date, timedelta

from pydantic import BaseModel

from .graph import Graph, Row

THING_ID = re.compile(r"\b(?:L|WO|SO|PO|WC|S|M|C|A|V|QC|DOC|Q)-\d{1,6}\b")
DESK = "https://millgraph.example/source/desk"
# A use counts until the desk has replaced it with another one.
CURRENT_USE = """?use a mg:Use ; mg:by ?wo ; mg:from ?source ; mg:quantity ?qty .
  ?wo mg:state "planned" . FILTER NOT EXISTS { ?newer mg:insteadOf ?use }"""


class NotFound(Exception):
    """The text is meant for the agent, which can act on it."""


class Lot(BaseModel):
    id: str
    part: str
    supplier: str | None = None
    on_hand: int
    free: int
    certified: bool
    held: bool


class Order(BaseModel):
    id: str
    customer: str
    part: str
    qty: int
    due: date
    programme: str
    state: str


class WorkOrder(BaseModel):
    id: str
    part: str
    qty: int
    center: str
    start: date
    hours: int
    state: str
    order: str | None = None
    due: date | None = None
    programme: str | None = None


class Need(BaseModel):
    """A planned work order that wants a quantity from one supply."""

    use: str
    work_order: str
    source: str
    part: str
    qty: int
    start: date
    order: str | None = None
    due: date | None = None
    programme: str | None = None


class Trace(BaseModel):
    start: str
    lots: list[Lot]
    work_orders: list[WorkOrder]
    orders: list[Order]
    links: list[tuple[str, str]]


class CenterOption(BaseModel):
    center: str
    start: date
    ends: date
    on_time: bool


def check_id(text: str) -> str:
    """Ids go into a query as text, so nothing else may pass."""
    if not THING_ID.fullmatch(text):
        raise NotFound(f"{text[:40]!r} isn't an id. Ids look like L-4471, WO-810 or SO-9001.")
    return f"id:{text}"


def only(ids: list[str]) -> str:
    """Goes first in a query. Then the store starts from these few things, and not from every lot there is."""
    return f"VALUES ?id {{ {' '.join(check_id(i) for i in ids)} }}"


def last_day(start: date, hours: int, hours_per_day: int) -> date:
    left, day = math.ceil(hours / hours_per_day), start
    while True:
        if day.weekday() < 5:
            left -= 1
            if left == 0:
                return day
        day += timedelta(days=1)


def work_days(start: date, end: date) -> int:
    return sum((start + timedelta(days=i)).weekday() < 5 for i in range((end - start).days + 1))


class Facts:
    def __init__(self, graph: Graph):
        self.graph = graph

    async def kind(self, thing: str) -> str | None:
        found = await self.graph.query(
            f"SELECT ?k {{ {check_id(thing)} a ?k . VALUES ?k {{ mg:Lot mg:PurchaseOrder mg:WorkOrder mg:WorkCenter "
            "mg:Order mg:Supplier mg:Part mg:Certificate mg:Document } } LIMIT 1"
        )
        return found[0]["k"] if found else None

    async def lots(self, where: str) -> list[Lot]:
        found = await self.graph.query(f"""
          SELECT DISTINCT ?id ?part ?supplier ?on_hand ?certified ?held {{
            {where} ?id a mg:Lot ; mg:ofPart ?part ; mg:onHand ?on_hand .
            OPTIONAL {{ ?id mg:suppliedBy ?supplier }}
            # A part that we made has our own checks. A bought one needs a certificate.
            BIND(EXISTS {{ ?wo mg:produced ?id }} || (EXISTS {{ ?c mg:covers ?id ; mg:result "pass" }}
                 && NOT EXISTS {{ ?f mg:covers ?id ; mg:result "fail" }}) AS ?certified)
            BIND(EXISTS {{ ?id mg:heldBy ?case }} AS ?held)
          }} ORDER BY ?id""")
        planned = await self.graph.query(f"SELECT ?source (SUM(?qty) AS ?sum) {{ {CURRENT_USE} }} GROUP BY ?source")
        taken = {r["source"]: r["sum"] for r in planned}
        return [Lot(**r, free=max(0, r["on_hand"] - taken.get(r["id"], 0))) for r in found]

    async def lot(self, lot: str) -> Lot:
        found = await self.lots(only([lot]))
        if not found:
            raise NotFound(f"There is no lot {lot}.")
        return found[0]

    async def orders(self, where: str) -> list[Order]:
        found = await self.graph.query(f"""
          SELECT DISTINCT ?id ?customer ?part ?qty ?due ?programme ?state {{
            {where} ?id a mg:Order ; mg:customer ?customer ; mg:ofPart ?part ; mg:quantity ?qty ; mg:due ?due ;
                mg:programme ?programme ; mg:state ?state }} ORDER BY ?id""")
        return [Order(**r) for r in found]

    async def work_orders(self, where: str) -> list[WorkOrder]:
        found = await self.graph.query(f"""
          SELECT DISTINCT ?id ?part ?qty ?center ?start ?hours ?state ?order ?due ?programme {{
            {where} ?id a mg:WorkOrder ; mg:makes ?part ; mg:quantity ?qty ; mg:at ?at ; mg:start ?planned ;
                mg:hours ?hours ; mg:state ?state .
            OPTIONAL {{ ?id mg:movedTo ?moved ; mg:movedStart ?later }}
            BIND(COALESCE(?moved, ?at) AS ?center) BIND(COALESCE(?later, ?planned) AS ?start)
            OPTIONAL {{ ?id mg:delivers ?order . ?order mg:due ?due ; mg:programme ?programme }}
          }} ORDER BY ?id""")
        return [WorkOrder(**r) for r in found]

    async def work_order(self, wo: str) -> WorkOrder:
        found = await self.work_orders(only([wo]))
        if not found:
            raise NotFound(f"There is no work order {wo}.")
        return found[0]

    async def trace(self, start: str) -> Trace:
        """Everything that a fault in this lot can reach, whatever the number of steps."""
        thing = check_id(start)
        if await self.kind(start) not in ("Lot", "PurchaseOrder"):
            raise NotFound(f"{start} isn't a lot or a purchase order that we know.")
        links = await self.graph.query(
            f"SELECT DISTINCT ?a ?b {{ {thing} mg:leadsTo* ?a . ?a mg:leadsTo ?b }} ORDER BY ?a ?b"
        )
        reached = sorted({start} | {r["b"] for r in links})
        return Trace(
            start=start,
            lots=await self.lots(only(reached)),
            work_orders=await self.work_orders(only(reached)),
            orders=await self.orders(only(reached)),
            links=[(r["a"], r["b"]) for r in links],
        )

    async def needs(self, source: str) -> list[Need]:
        """Planned work that still counts on this supply."""
        return await self._needs(f"FILTER(?source = {check_id(source)})")

    async def _needs(self, where: str) -> list[Need]:
        found = await self.graph.query(f"""
          SELECT ?use ?work_order ?source ?part ?qty ?start ?order ?due ?programme {{
            {CURRENT_USE.replace("?wo", "?work_order")}
            ?source mg:ofPart ?part . ?work_order mg:start ?planned . {where}
            OPTIONAL {{ ?work_order mg:movedStart ?later }} BIND(COALESCE(?later, ?planned) AS ?start)
            OPTIONAL {{ ?work_order mg:delivers ?order . ?order mg:due ?due ; mg:programme ?programme }}
          }} ORDER BY ?start ?work_order ?part""")
        return [Need(**r) for r in found]

    async def needs_of(self, wo: str) -> list[Need]:
        return await self._needs(f"FILTER(?work_order = {check_id(wo)})")

    async def alternates(self, part: str) -> list[Row]:
        return await self.graph.query(f"""
          SELECT ?part ?programme ?document {{
            ?a mg:replaces {check_id(part)} ; mg:with ?part ; mg:programme ?programme ; mg:document ?document
          }} ORDER BY ?part ?programme""")

    async def stock(self, part: str) -> list[Lot]:
        return await self.lots(f"?id mg:ofPart {check_id(part)} .")

    async def work_at(self, center: str, until: date) -> list[WorkOrder]:
        if await self.kind(center) != "WorkCenter":
            raise NotFound(f"There is no work center {center}.")
        found = await self.work_orders('?id mg:state "planned" .')
        return [w for w in found if w.center == center and w.start < until]

    async def center_options(self, wo: str, closed: str, until: date) -> list[CenterOption]:
        """Where and when this work order could run while one center is closed until a day."""
        work = await self.work_order(wo)
        centers = await self.graph.query(
            f"SELECT ?id ?hours {{ ?id mg:qualifiedFor {check_id(work.part)} ; mg:hoursPerDay ?hours }} ORDER BY ?id"
        )
        planned = await self.work_orders('?id mg:state "planned" .')
        options = []
        for c in centers:
            start = max(work.start, until) if c["id"] == closed else work.start
            end = last_day(start, work.hours, c["hours"])
            limit = work.due or end
            busy = sum(w.hours for w in planned if w.center == c["id"] and w.id != wo and start <= w.start <= limit)
            room = work_days(start, limit) * c["hours"] - busy
            on_time = end <= limit and (c["id"] == closed or room >= work.hours)
            options.append(CenterOption(center=c["id"], start=start, ends=end, on_time=on_time))
        return options

    async def certificates(self, lot: str) -> list[Row]:
        return await self.graph.query(f"""
          SELECT ?id ?test ?result ?issuer {{
            ?id mg:covers {check_id(lot)} ; mg:test ?test ; mg:result ?result ; mg:issuedBy ?issuer .
            ?issuer a mg:Supplier }} ORDER BY ?id""")

    async def find(self, text: str) -> list[Row]:
        """Things whose id or name has some of these words, the best match first."""
        asked = [w for w in dict.fromkeys(re.findall(r"[a-z0-9-]+", text.lower())) if len(w) > 2][:8]
        if not asked:
            return []
        points = " + ".join(f'IF(CONTAINS(?text, "{w}"), 1, 0)' for w in asked)
        return await self.graph.query(f"""
          SELECT DISTINCT ?id ?name ?kind {{
            VALUES ?kind {{ mg:Lot mg:PurchaseOrder mg:WorkOrder mg:WorkCenter mg:Order mg:Supplier mg:Part }}
            ?id a ?kind . OPTIONAL {{ ?id rdfs:label ?name }}
            BIND(LCASE(CONCAT(STRAFTER(STR(?id), "/id/"), " ", COALESCE(?name, ""))) AS ?text)
            BIND({points} AS ?points) FILTER(?points > 0)
          }} ORDER BY DESC(?points) ?id LIMIT 10""")

    async def promised(self, purchase: str) -> date | None:
        found = await self.graph.query(f"SELECT ?due {{ {check_id(purchase)} a mg:PurchaseOrder ; mg:due ?due }}")
        return date.fromisoformat(found[0]["due"]) if found else None

    async def look_up(self, thing: str) -> list[Row]:
        """What is said directly about one thing."""
        return await self.graph.query(f"""
          SELECT DISTINCT ?property ?value {{ {check_id(thing)} ?property ?value
            FILTER(STRSTARTS(STR(?property), STR(mg:)) || ?property = rdfs:label)
            FILTER(?property != mg:leadsTo && ?property != mg:supplies) }} ORDER BY ?property ?value LIMIT 40""")

    async def deliveries(self, supplier: str, first: date, last: date) -> list[Row]:
        """Lots that a supplier delivered between two days. If there are none, it says when there were some."""
        every = await self.graph.query(f"""
          SELECT ?lot ?part ?name ?received {{
            ?lot mg:suppliedBy {check_id(supplier)} ; mg:received ?received ; mg:ofPart ?part . ?part rdfs:label ?name
          }} ORDER BY DESC(?received) LIMIT 200""")
        found = [r for r in every if str(first) <= r["received"] <= str(last)]
        if not found:
            days = ", ".join(dict.fromkeys(r["received"] for r in every[:5])) or "never"
            raise NotFound(f"{supplier} delivered nothing between {first} and {last}. Its last deliveries: {days}.")
        return found

    async def supplier_names(self) -> dict[str, str]:
        found = await self.graph.query("SELECT DISTINCT ?id ?name { ?id a mg:Supplier ; rdfs:label ?name }")
        return {r["id"]: r["name"] for r in found}
