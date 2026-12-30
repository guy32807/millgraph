"""Plays every agent with fixed rules. No model, no cost, and always the same answer.

It has three jobs. Tests and a first look need no model. A case can go on when the model fails. And it is the
baseline: if a model can't beat these rules, it isn't worth its price.
"""

import re
from collections import defaultdict
from datetime import date

from .facts import THING_ID
from .toolbox import ToolBox, ToolFailed
from .types import Action, Assignment, Event, Fact, Finding, OpenPoint, Plan, Proposal

MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]


def count(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


def ids(text: str, *kinds: str) -> list[str]:
    return list(dict.fromkeys(x for x in THING_ID.findall(text) if x.split("-")[0] in kinds))


def last_date(text: str, today: date) -> date | None:
    found = [date.fromisoformat(d) for d in re.findall(r"\b\d{4}-\d\d-\d\d\b", text)]
    for name, day in re.findall(rf"\b({'|'.join(MONTHS)}) (\d{{1,2}})\b", text.lower()):
        month = MONTHS.index(name) + 1
        found.append(date(today.year + (month < today.month), month, int(day)))
    return max((d for d in found if d > today), default=None)


def intake(notice: str, answers: list[str], today: date) -> Event:
    text = "\n".join([notice, *answers])
    # What a person answered counts more than what the notice said.
    said = answers[-1] if answers and ids(answers[-1], "L", "PO", "WC") else notice
    until = last_date(text, today)
    if (centers := ids(said, "WC")) and until:
        return Event(kind="center_down", subjects=centers[:1], until=until)
    if (orders := ids(said, "PO")) and until:
        return Event(kind="late_delivery", subjects=orders[:1], until=until)
    if lots := ids(said, "L"):
        return Event(kind="bad_lot", subjects=lots)
    return Event(
        kind="unclear",
        question="Which lot, purchase order or work center is this about, and until which day?",
    )


def plan(event: Event, findings: list[dict], comment: str = "") -> Plan:
    """`comment` is what a person wants changed. The rules understand only one wish: another lot than the named one."""
    done = {f["agent"] for f in findings}
    about = ", ".join(event.subjects) + (f" until {event.until}" if event.until else "")
    if event.kind == "center_down":
        if "scheduling" not in done:
            return Plan(
                reason="Work has to move.",
                assignments=[Assignment(agent="scheduling", task=f"Move work from {about}")],
            )
        return Plan(reason="Every work order has been looked at.")
    if not done:
        team = [Assignment(agent="impact", task=f"Find what {about} reaches")]
        if event.kind == "bad_lot":
            team.append(Assignment(agent="quality", task=f"Check the certificates of {about}"))
        return Plan(reason="First we need to know how far it goes.", assignments=team)
    unwanted = ids(comment, "L")
    if "sourcing" not in done or unwanted:
        lots = [
            x
            for f in findings
            if f["agent"] == "impact"
            for fact in f["facts"]
            for x in ids(" ".join(fact["evidence"]), "L")
        ]
        sources = ", ".join(dict.fromkeys(lots if event.kind == "bad_lot" else event.subjects))
        day = f" until {event.until}" if event.until else ""
        day += f" without {', '.join(unwanted)}" if unwanted else ""
        return Plan(
            reason="Planned work needs parts.",
            assignments=[Assignment(agent="sourcing", task=f"Replace {sources}{day}")],
        )
    return Plan(reason="There is enough for a proposal.")


async def specialist(name: str, task: str, event: Event, box: ToolBox) -> Finding:
    return await {
        "impact": impact,
        "quality": quality,
        "sourcing": sourcing,
        "scheduling": scheduling,
    }[name](task, event, box)


async def impact(task: str, event: Event, box: ToolBox) -> Finding:
    facts, actions, lots, orders = [], [], {}, {}
    if event.kind == "late_delivery":
        needs = [n for n in await box.ask("needs", source=event.subjects[0]) if n["start"] < str(event.until)]
        facts = [
            Fact(
                text=f"{n['work_order']} starts on {n['start']} and needs {n['qty']} of {n['part']}",
                evidence=[n["work_order"], n["part"]],
            )
            for n in needs
        ]
        return Finding(
            summary=f"{count(len(needs), 'planned work order')} can't wait for the parts.",
            facts=facts,
        )
    for subject in event.subjects:
        trace = await box.ask("trace", lot=subject)
        lots |= {x["id"]: x for x in trace["lots"]}
        orders |= {x["id"]: x for x in trace["orders"]}
        reached = [x["id"] for x in trace["lots"]]
        facts.append(Fact(text=f"{subject} is in {len(reached) - 1} other lots", evidence=reached))
    for lot in lots.values():
        if lot["on_hand"] and not lot["held"]:
            actions.append(Action(kind="hold_lot", lot=lot["id"]))
    shipped = [x for x in orders.values() if x["state"] == "shipped"]
    for order in shipped:
        inside = [x for x in lots if x not in event.subjects]
        text = (
            f"Your order {order['id']} contains material that we are checking again ({', '.join(event.subjects)}). "
            "Please don't install the parts until we have written to you with the result."
        )
        actions.append(Action(kind="tell_customer", order=order["id"], text=text))
        facts.append(
            Fact(
                text=f"{order['id']} has already shipped to {order['customer']}",
                evidence=[order["id"], *inside[-1:]],
            )
        )
    return Finding(
        summary=f"The problem reaches {count(len(lots), 'lot')} and {count(len(orders), 'customer order')}, {len(shipped)} already shipped.",
        facts=facts,
        actions=actions,
    )


async def quality(task: str, event: Event, box: ToolBox) -> Finding:
    facts = []
    for lot in event.subjects:
        found = await box.ask("certificates", lot=lot)
        for c in found:
            facts.append(
                Fact(
                    text=f"{c['id']} says {c['result']} for {lot}, but the notice withdraws it",
                    evidence=[c["id"]],
                )
            )
    documents = await box.ask(
        "search_documents",
        question="hold suspect lot certificate withdrawn",
        about=event.subjects,
    )
    facts += [Fact(text=d["title"], evidence=[d["id"]]) for d in documents[:2]]
    return Finding(
        summary="The certificate no longer counts, so the lot is held with everything made from it.",
        facts=facts,
    )


async def sourcing(task: str, event: Event, box: ToolBox) -> Finding:
    wanted, _, without = task.partition(" without ")
    sources, unwanted = ids(wanted, "L", "PO"), ids(without, "L")
    facts, actions, points = [], [], []
    taken: dict[str, int] = defaultdict(int)
    for source in sources:
        for need in await box.ask("needs", source=source):
            wo, part, qty = need["work_order"], need["part"], need["qty"]
            if event.until and need["start"] >= str(event.until):
                continue
            parts = [part] + [
                a["part"] for a in await box.ask("alternates", part=part) if a["programme"] == need["programme"]
            ]
            lots = [x for p in parts for x in await box.ask("stock", part=p)]
            fits = [
                x for x in lots
                if x["id"] not in sources + unwanted and x["certified"] and not x["held"] and x["free"] - taken[x["id"]] >= qty
            ]  # fmt: skip
            if fits:
                lot = fits[0]["id"]
                taken[lot] += qty
                actions.append(
                    Action(
                        kind="use_lot",
                        work_order=wo,
                        lot=lot,
                        qty=qty,
                        instead_of=source,
                    )
                )
                facts.append(Fact(text=f"{lot} has enough for {wo}", evidence=[lot, wo]))
                continue
            try:
                offers = await box.ask("get_quotes", part=part, qty=qty)
            except ToolFailed:
                offers = []
            fine = [q for q in offers if q["supplier"] and q["arrives"] <= need["start"]]
            if fine:
                actions.append(
                    Action(
                        kind="buy",
                        work_order=wo,
                        quote=fine[0]["id"],
                        qty=qty,
                        instead_of=source,
                    )
                )
                facts.append(
                    Fact(
                        text=f"{fine[0]['supplier_name']} can deliver {part} in time for {wo}",
                        evidence=[fine[0]["id"], wo],
                    )
                )
            else:
                points.append(
                    OpenPoint(
                        about=wo,
                        reason=f"No stock, approved alternate or timely offer for {qty} of {part}.",
                    )
                )
    summary = f"{count(len(actions), 'need')} can be covered. {count(len(points), 'need')} can't."
    return Finding(summary=summary, facts=facts, actions=actions, open_points=points)


async def scheduling(task: str, event: Event, box: ToolBox) -> Finding:
    facts, actions, points = [], [], []
    for work in await box.ask("work_at", center=event.subjects[0], until=str(event.until)):
        options = await box.ask(
            "center_options",
            work_order=work["id"],
            closed=event.subjects[0],
            until=str(event.until),
        )
        fine = sorted((o for o in options if o["on_time"]), key=lambda o: o["ends"])
        if fine:
            actions.append(
                Action(
                    kind="move",
                    work_order=work["id"],
                    center=fine[0]["center"],
                    start=fine[0]["start"],
                )
            )
            facts.append(
                Fact(
                    text=f"{work['id']} can end on {fine[0]['ends']} at {fine[0]['center']}",
                    evidence=[work["id"], fine[0]["center"]],
                )
            )
        else:
            points.append(
                OpenPoint(
                    about=work["id"],
                    reason=f"No qualified center can finish it by {work.get('due')}.",
                )
            )
    summary = f"{count(len(actions), 'work order')} can still be on time. {count(len(points), 'work order')} can't."
    return Finding(summary=summary, facts=facts, actions=actions, open_points=points)


def propose(event: Event, findings: list[dict]) -> Proposal:
    """Puts together what the specialists suggest. If one has reported twice, the newer report counts."""
    newest = {f["agent"]: f for f in findings}.values()
    return Proposal(
        summary=" ".join(f["summary"] for f in newest if f["agent"] != "quality") or "Nothing is affected.",
        actions=[Action(**a) for f in newest for a in f["actions"]],
        open_points=[OpenPoint(**p) for f in newest for p in f["open_points"]],
    )
