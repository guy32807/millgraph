"""What the agents hand to each other. Free text between agents loses facts on the way, so everything has a shape."""

from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from .facts import THING_ID

AgentName = Literal["impact", "quality", "sourcing", "scheduling"]
EventKind = Literal["bad_lot", "late_delivery", "center_down", "unclear"]


class Event(BaseModel):
    """What happened, in terms that the graph knows."""

    kind: EventKind
    subjects: list[str] = Field(
        default=[],
        description="bad_lot: lot ids. late_delivery: one PO id. center_down: one WC id.",
    )
    until: date | None = Field(
        default=None,
        description="late_delivery: the new arrival day. center_down: the first day it runs again.",
    )
    days_late: int | None = Field(
        default=None,
        gt=0,
        description="late_delivery: only if the notice says how much later it comes, and gives no day. Two weeks are 14.",
    )
    claim: str = Field(
        default="",
        max_length=200,
        description="What the notice says is wrong, in a few words",
    )
    question: str | None = Field(default=None, description="unclear: the one question to ask a person")

    @model_validator(mode="after")
    def complete(self) -> Self:
        if self.kind == "bad_lot":
            self.until = self.days_late = None  # a day means nothing here, and later steps would act on it
        if self.kind == "unclear":
            if not self.question:
                raise ValueError("an unclear event needs a question for a person")
        elif not self.subjects:
            raise ValueError("name at least one subject, or use the kind unclear")
        elif self.kind != "bad_lot" and (not (self.until or self.days_late) or len(self.subjects) != 1):
            raise ValueError("this kind needs exactly one subject and the day in until")
        return self


class Action(BaseModel):
    """One change. A person approves it, and then code carries it out. No agent can do it."""

    kind: Literal["hold_lot", "use_lot", "buy", "move", "tell_customer"]
    lot: str | None = Field(
        default=None,
        description="hold_lot: the lot to hold. use_lot: the lot to take from",
    )
    work_order: str | None = Field(default=None, description="use_lot, buy and move: the work order that is helped")
    instead_of: str | None = Field(default=None, description="use_lot and buy: the lot or PO that is replaced")
    qty: int | None = Field(default=None, gt=0, description="use_lot and buy: the quantity")
    quote: str | None = Field(default=None, description="buy: the quote id")
    center: str | None = Field(default=None, description="move: the work center")
    start: date | None = Field(default=None, description="move: the first day")
    order: str | None = Field(default=None, description="tell_customer: the order id")
    text: str | None = Field(default=None, description="tell_customer: a short draft that a person will send")

    @model_validator(mode="after")
    def complete(self) -> Self:
        needed = {
            "hold_lot": ("lot",),
            "use_lot": ("work_order", "lot", "qty", "instead_of"),
            "buy": ("work_order", "quote", "qty", "instead_of"),
            "move": ("work_order", "center", "start"),
            "tell_customer": ("order", "text"),
        }[self.kind]
        if missing := [name for name in needed if not getattr(self, name)]:
            raise ValueError(f"{self.kind} also needs {', '.join(missing)}")
        return self


class OpenPoint(BaseModel):
    """Something the team couldn't solve. Saying so is a good result."""

    about: str = Field(
        pattern=r"^WO-\d+$",
        description="The id of the work order that stays without a solution",
    )
    reason: str


class Fact(BaseModel):
    text: str
    evidence: list[str] = Field(description="Ids from the tool results that show it, such as L-4471")

    @field_validator("evidence", mode="before")
    @classmethod
    def only_ids(cls, given: list[str]) -> list[str]:
        """Models like to quote the whole row. The ids in it are what we can check."""
        return list(dict.fromkeys(x for text in given for x in THING_ID.findall(str(text))))


class Finding(BaseModel):
    """What one specialist reports."""

    summary: str = Field(description="One or two plain sentences")
    facts: list[Fact] = []
    actions: list[Action] = []
    open_points: list[OpenPoint] = []

    @field_validator("facts")
    @classmethod
    def with_evidence(cls, facts: list[Fact]) -> list[Fact]:
        """What nobody can check isn't a fact, so it isn't passed on."""
        return [f for f in facts if f.evidence]


class Assignment(BaseModel):
    agent: AgentName
    task: str = Field(description="What to find out, with every id that the specialist needs")


class Plan(BaseModel):
    """Who works next. An empty list means that there is enough to write the proposal."""

    reason: str
    assignments: list[Assignment] = Field(default=[], max_length=4)


class Proposal(BaseModel):
    summary: str = Field(description="Two or three plain sentences for the person who decides")
    actions: list[Action] = []
    open_points: list[OpenPoint] = []


class Quote(BaseModel):
    id: str
    supplier: str
    supplier_name: str
    part: str
    qty: int
    price_each: float
    arrives: date
    note: str = ""


class Decision(BaseModel):
    verdict: Literal["approve", "change", "reject"]
    comment: str = Field(default="", max_length=500)
    by: str
