"""Each test breaks one rule in a proposal that is otherwise right."""

from datetime import date

import pytest

from millgraph.policy import check, check_event
from millgraph.types import Action, Event, OpenPoint, Proposal, Quote

TODAY = date(2027, 1, 11)
HEAT = Event(kind="bad_lot", subjects=["L-4471"])
LATE = Event(kind="late_delivery", subjects=["PO-310"], until=date(2027, 3, 1))
DOWN = Event(kind="center_down", subjects=["WC-10"], until=date(2027, 1, 25))


def hold(*lots):
    return [Action(kind="hold_lot", lot=x) for x in lots]


def use(work_order, lot, qty, instead_of):
    return Action(kind="use_lot", work_order=work_order, lot=lot, qty=qty, instead_of=instead_of)


def quote(**changes):
    offer = {
        "id": "Q-1000",
        "supplier": "S-60",
        "supplier_name": "Quayside Seals Ltd",
        "part": "C-140",
        "qty": 6,
        "price_each": 48,
        "arrives": date(2027, 1, 23),
    }
    return Quote(**{**offer, **changes})


HOLDS = hold("L-4471", "L-5101", "L-5103", "L-6001", "L-6002")
TELL = Action(kind="tell_customer", order="SO-9001", text="We are checking material in your order.")
ROD, BRACKET = use("WO-810", "L-4480", 30, "L-4471"), use("WO-811", "L-4480", 20, "L-4471")
OPEN = [OpenPoint(about="WO-831", reason="No other actuators")]
SEALS = use("WO-822", "L-4545", 4, "PO-310")
BUY = Action(kind="buy", work_order="WO-823", quote="Q-1000", qty=6, instead_of="PO-310")


async def problems(facts, event, actions, points=(), quotes=()):
    proposal = Proposal(summary="Test", actions=actions, open_points=list(points))
    return " | ".join(await check(facts, event, proposal, list(quotes), TODAY))


async def test_a_right_proposal_passes(facts):
    assert await problems(facts, HEAT, [*HOLDS, TELL, ROD, BRACKET], OPEN) == ""
    assert await problems(facts, LATE, [SEALS, BUY], quotes=[quote()]) == ""


@pytest.mark.parametrize(
    ("actions", "points", "says"),
    [
        ([*HOLDS[:-1], TELL, ROD, BRACKET], OPEN, "L-6002 contains or is the suspect lot"),
        ([*HOLDS, *hold("L-4480"), TELL, ROD, BRACKET], OPEN, "L-4480 isn't affected"),
        ([*HOLDS, ROD, BRACKET], OPEN, "customer must be told"),
        ([*HOLDS, TELL, ROD], OPEN, "WO-811 still needs 20"),
        ([*HOLDS, TELL, ROD], [*OPEN, OpenPoint(about="WO-811", reason="?")], "could cover it"),
        ([*HOLDS, TELL, ROD, BRACKET], [], "WO-831 still needs"),
        ([*HOLDS, TELL, ROD, BRACKET], [*OPEN, OpenPoint(about="WO-812", reason="?")], "isn't affected work"),
        ([*HOLDS, TELL, ROD, use("WO-811", "L-4490", 20, "L-4471")], OPEN, "no passing certificate"),
        ([*HOLDS, TELL, ROD, use("WO-811", "L-4471", 20, "L-4471")], OPEN, "suspect or on hold"),
        ([*HOLDS, TELL, ROD, use("WO-811", "L-4501", 20, "L-4471")], OPEN, "isn't approved instead of"),
        ([*HOLDS, TELL, ROD, use("WO-811", "L-9999", 20, "L-4471")], OPEN, "There is no lot L-9999"),
        ([*HOLDS, TELL, ROD, use("WO-811", "L-4480", 61, "L-4471")], OPEN, "L-4480 has 90 free"),
    ],
)
async def test_a_bad_lot(facts, actions, points, says):
    assert says in await problems(facts, HEAT, actions, points)


async def test_a_customer_without_suspect_parts_isnt_worried(facts):
    """A local model did this: the delivery was late, and it wrote to a customer whose order was never in danger."""
    letter = Action(kind="tell_customer", order="SO-9003", text="Your order is late.")
    assert "SO-9003 hasn't shipped" in await problems(facts, LATE, [SEALS, BUY, letter], quotes=[quote()])


async def test_an_alternate_counts_for_its_programme_only(facts):
    found = await problems(facts, LATE, [SEALS, use("WO-823", "L-4545", 6, "PO-310")])
    assert found == "C-141 isn't approved instead of C-140 for Osprey."


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"supplier": "", "supplier_name": "Bargain Seals"}, "isn't in our supplier list, whatever"),
        ({"arrives": date(2027, 2, 11)}, "after WO-823 starts"),
        ({"qty": 5}, "doesn't fit"),
        ({"part": "C-130"}, "doesn't fit"),
        ({"id": "Q-2000"}, "There is no quote Q-1000"),
    ],
)
async def test_quotes(facts, changes, says):
    assert says in await problems(facts, LATE, [SEALS, BUY], quotes=[quote(**changes)])


@pytest.mark.parametrize(
    ("center", "start", "says"),
    [
        ("WC-11", "2027-01-13", ""),
        ("WC-20", "2027-01-13", "isn't qualified"),
        ("WC-11", "2027-01-12", "can start on 2027-01-13"),
        ("WC-10", "2027-01-25", ""),
    ],
)
async def test_moving_work(facts, center, start, says):
    move = Action(kind="move", work_order="WO-810", center=center, start=date.fromisoformat(start))
    found = await problems(facts, DOWN, [move], [OpenPoint(about="WO-812", reason="Only WC-10 can grind")])
    assert (says in found) if says else found == ""


async def test_solved_work_isnt_open_too(facts):
    """A local model moved a work order, and then listed it as a problem that nobody could solve."""
    move = Action(kind="move", work_order="WO-810", center="WC-11", start=date(2027, 1, 13))
    points = [OpenPoint(about=x, reason="?") for x in ("WO-810", "WO-812")]
    assert await problems(facts, DOWN, [move], points) == "WO-810 is solved by this proposal, so it can't also be open."


async def test_work_that_could_be_saved_cant_be_left_open(facts):
    points = [OpenPoint(about=x, reason="?") for x in ("WO-810", "WO-812")]
    assert "WO-810 is left open, but it could still" in await problems(facts, DOWN, [], points)


@pytest.mark.parametrize(
    ("event", "notice", "asks"),
    [
        (HEAT, "Brandt Titanium: lot L-4471 is bad.", None),
        (Event(kind="bad_lot", subjects=["L-4999"]), "Lot L-4999 is bad.", "L-4999"),
        (Event(kind="bad_lot", subjects=["PO-310"]), "PO-310 is bad.", "PO-310"),
        (Event(kind="bad_lot", subjects=["L-4472"]), "Corvid Steel: L-4472 is bad.", "came from Brandt"),
        (Event(kind="unclear", question="Which one?"), "Something is bad.", "Which one?"),
    ],
)
async def test_a_notice_must_fit_what_we_know(facts, event, notice, asks):
    found = await check_event(facts, event, notice)
    assert found is None if asks is None else asks in (found or "")
