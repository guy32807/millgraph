"""The rules that no agent can talk its way around.

The same checks run on a proposal from a model and from the fixed rules, and once more just before anything is
changed, because the stock may have changed while a person was deciding.
"""

from collections import defaultdict
from datetime import date

from .facts import Facts, Lot, Need, NotFound
from .types import Action, Event, Proposal, Quote


class Situation:
    """What the graph itself says must be dealt with. Code works this out, once, and the agents get it as a list. A model
    is good at choosing between lots. It isn't good at finding all of them."""

    def __init__(self, blocked: set[str], holds: set[str], shipped: set[str], needs: list[Need], work: set[str]):
        self.blocked, self.holds, self.shipped, self.needs, self.work = blocked, holds, shipped, needs, work

    def open_for(self, findings: list[dict]) -> dict[str, list]:
        """What no specialist has answered yet, by the kind of action that would answer it."""
        actions = [a for f in findings for a in f["actions"]]
        points = {p["about"] for f in findings for p in f["open_points"]}
        covered = {(a["work_order"], a["instead_of"]) for a in actions if a["kind"] in ("use_lot", "buy")}
        held = {a["lot"] for a in actions if a["kind"] == "hold_lot"}
        told = {a["order"] for a in actions if a["kind"] == "tell_customer"}
        moved = {a["work_order"] for a in actions if a["kind"] == "move"}
        replace = [n for n in self.needs if (n.work_order, n.source) not in covered and n.work_order not in points]
        still = {
            "hold": sorted(self.holds - held),
            "tell_customer": sorted(self.shipped - told),
            "replace": [n.model_dump(mode="json", exclude={"use", "due"}) for n in replace],
            "move": sorted(self.work - moved - points),
        }
        return {what: things for what, things in still.items() if things}


async def situation(facts: Facts, event: Event) -> Situation:
    blocked, holds, shipped, needs, work = set(), set(), set(), [], set()
    for subject in event.subjects:
        if event.kind == "center_down":
            assert event.until
            work |= {w.id for w in await facts.work_at(subject, event.until)}
        elif event.kind == "late_delivery":
            assert event.until
            needs += [n for n in await facts.needs(subject) if n.start < event.until]
        else:
            trace = await facts.trace(subject)
            for lot in trace.lots:
                if lot.id in blocked:
                    continue
                blocked.add(lot.id)
                needs += await facts.needs(lot.id)
                if lot.on_hand and not lot.held:
                    holds.add(lot.id)
            shipped |= {o.id for o in trace.orders if o.state == "shipped"}
    return Situation(blocked, holds, shipped, needs, work)


async def parts_for(facts: Facts, need: Need) -> set[str]:
    """The part itself, and what is approved instead of it for this programme."""
    return {need.part} | {a["part"] for a in await facts.alternates(need.part) if a["programme"] == need.programme}


async def lots_for(facts: Facts, need: Need, blocked: set[str]) -> list[Lot]:
    """Lots that could cover this need alone, the wanted part first."""
    parts = sorted(await parts_for(facts, need), key=lambda p: p != need.part)
    lots = [lot for part in parts for lot in await facts.stock(part)]
    return [x for x in lots if x.id not in blocked and x.certified and not x.held and x.free >= need.qty]


async def check(facts: Facts, event: Event, proposal: Proposal, quotes: list[Quote], today: date) -> list[str]:
    """Everything that is wrong with a proposal, in words that its author can act on. Empty means that it may go to
    a person."""
    now = await situation(facts, event)
    wrong: list[str] = []
    by_kind: dict[str, list[Action]] = defaultdict(list)
    for action in proposal.actions:
        by_kind[action.kind].append(action)
    left_open = {p.about for p in proposal.open_points}

    held = {a.lot for a in by_kind["hold_lot"] if a.lot}
    wrong += [f"{lot} contains or is the suspect lot, and must be held." for lot in sorted(now.holds - held)]
    wrong += [f"{lot} isn't affected, or has nothing on hand. Don't hold it." for lot in sorted(held - now.holds)]
    told = {a.order for a in by_kind["tell_customer"] if a.order}
    wrong += [
        f"{order} has shipped with suspect parts. Its customer must be told." for order in sorted(now.shipped - told)
    ]

    wrong += [
        f"{order[:40]} hasn't shipped with suspect parts. Don't write to its customer."
        for order in sorted(told - now.shipped)
    ]

    waiting = {n.work_order for n in now.needs} | now.work
    wrong += [f"{x[:40]} isn't affected work, so it can't be an open point." for x in sorted(left_open - waiting)]

    covered: dict[str, int] = defaultdict(int)
    taken: dict[str, int] = defaultdict(int)
    needs = {(n.work_order, n.source): n for n in now.needs}
    offers = {q.id: q for q in quotes}
    suppliers = await facts.supplier_names()
    for a in by_kind["use_lot"] + by_kind["buy"]:
        assert a.work_order and a.instead_of and a.qty
        need = needs.get((a.work_order, a.instead_of))
        if not need:
            wrong.append(f"{a.work_order} doesn't need anything instead of {a.instead_of}.")
            continue
        covered[need.use] += a.qty
        if a.kind == "buy":
            quote = offers.get(a.quote or "")
            if not quote:
                wrong.append(f"There is no quote {a.quote}.")
            elif quote.part not in await parts_for(facts, need) or quote.qty < a.qty:
                wrong.append(f"Quote {quote.id} doesn't fit {a.work_order}: it is for {quote.qty} of {quote.part}.")
            elif quote.arrives > need.start:
                wrong.append(
                    f"Quote {quote.id} arrives on {quote.arrives}, after {a.work_order} starts on {need.start}."
                )
            elif quote.supplier not in suppliers:
                wrong.append(f"{quote.supplier_name} isn't in our supplier list, whatever its quote says.")
            continue
        assert a.lot
        try:
            lot = await facts.lot(a.lot)
        except NotFound as e:
            wrong.append(str(e))
            continue
        taken[lot.id] += a.qty
        if lot.id in now.blocked or lot.held:
            wrong.append(f"{lot.id} is suspect or on hold, so {a.work_order} can't use it.")
        elif not lot.certified:
            wrong.append(f"{lot.id} has no passing certificate, so {a.work_order} can't use it.")
        elif lot.part not in await parts_for(facts, need):
            wrong.append(f"{lot.part} isn't approved instead of {need.part} for {need.programme}.")
        elif taken[lot.id] > lot.free:
            wrong.append(f"{lot.id} has {lot.free} free, and the proposal takes {taken[lot.id]}.")
    unsolved = set()
    for need in now.needs:
        if covered[need.use] >= need.qty:
            continue
        unsolved.add(need.work_order)
        if need.work_order not in left_open:
            wrong.append(f"{need.work_order} still needs {need.qty} of {need.part} instead of {need.source}.")
        elif choices := [x for x in await lots_for(facts, need, now.blocked) if taken[x.id] + need.qty <= x.free]:
            wrong.append(f"{need.work_order} is left open, but {choices[0].id} could cover it.")

    moved = set()
    for a in by_kind["move"]:
        assert a.work_order and a.center and a.start
        moved.add(a.work_order)
        if a.work_order not in now.work or not event.until:
            wrong.append(f"{a.work_order} doesn't have to move.")
            continue
        options = await facts.center_options(a.work_order, event.subjects[0], event.until)
        option = next((o for o in options if o.center == a.center), None)
        if not option:
            wrong.append(f"{a.center} isn't qualified for {a.work_order}.")
        elif not option.on_time:
            wrong.append(f"{a.work_order} can't be finished on time at {a.center}.")
        elif a.start != option.start:
            wrong.append(f"At {a.center}, {a.work_order} can start on {option.start}, not on {a.start}.")
    unsolved |= now.work - moved
    wrong += [
        f"{x} is solved by this proposal, so it can't also be open." for x in sorted(left_open & waiting - unsolved)
    ]
    for wo in sorted(now.work - moved):
        if wo not in left_open:
            wrong.append(f"{wo} runs at {event.subjects[0]} before {event.until}. Move it or leave it open.")
        elif any(o.on_time for o in await facts.center_options(wo, event.subjects[0], event.until or today)):
            wrong.append(f"{wo} is left open, but it could still be finished on time.")
    return wrong


async def check_event(facts: Facts, event: Event, notice: str) -> str | None:
    """The question for a person, if the notice doesn't match what we know."""
    wanted = {
        "bad_lot": "Lot",
        "late_delivery": "PurchaseOrder",
        "center_down": "WorkCenter",
    }.get(event.kind)
    if not wanted:
        return event.question
    for subject in event.subjects:
        try:
            kind = await facts.kind(subject)
        except NotFound as e:
            return str(e)
        if kind != wanted:
            return (
                f"The notice seems to be about {subject}, but we don't know a {wanted} with that id. Which one is it?"
            )
        if event.kind != "bad_lot":
            continue
        ours = (await facts.lot(subject)).supplier
        named = [i for i, name in (await facts.supplier_names()).items() if name.split()[0].lower() in notice.lower()]
        if ours and named and ours not in named:
            names = await facts.supplier_names()
            return (
                f"The notice names {names[named[0]]}, but {subject} came from {names[ours]}. "
                "Which lot does the notice mean?"
            )
    return None
