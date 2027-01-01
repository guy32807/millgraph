"""Takes the place of LangGraph, as far as the team uses it: nodes that run side by side, a state that is saved after
every step, and pauses that wait for a person."""

import asyncio
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, get_type_hints

START, END = "__start__", "__end__"
answer_for: ContextVar[list] = ContextVar("answer_for")


@dataclass
class Send:
    node: str
    arg: Any


@dataclass
class Command:
    resume: Any = None
    goto: str = ""
    update: dict = field(default_factory=dict)


@dataclass
class Interrupt:
    value: Any
    id: str


class Paused(Exception):
    pass


def interrupt(value):
    """The first time it stops the node. When the answer is there, the node starts again and gets it here."""
    if answers := answer_for.get():
        return answers[0]
    raise Paused(value)


@dataclass
class Saved:
    values: dict = field(default_factory=dict)
    next: list[Send] = field(default_factory=list)
    interrupts: list[Interrupt] = field(default_factory=list)


class MemorySaver:
    """One store for the whole page. An evaluation gets its own."""

    def __init__(self):
        self.threads = {}


ours = MemorySaver()


class SavedCases(MemorySaver):
    def __init__(self, _pool):
        self.threads = ours.threads


class StateGraph:
    def __init__(self, state):
        hints = get_type_hints(state, include_extras=True)
        self.adders = {k: t.__metadata__[0] for k, t in hints.items() if hasattr(t, "__metadata__")}
        self.nodes, self.edges, self.choices = {}, {}, {}

    def add_node(self, name, work, **_):
        self.nodes[name] = work

    def add_edge(self, start, end):
        self.edges[start] = end

    def add_conditional_edges(self, start, choose, _ends):
        self.choices[start] = choose

    def compile(self, checkpointer):
        return Team(self, checkpointer)


class Team:
    def __init__(self, graph, saver):
        self.graph, self.saver = graph, saver

    def saved(self, config) -> Saved:
        return self.saver.threads.setdefault(config["configurable"]["thread_id"], Saved())

    async def aget_state(self, config):
        return self.saved(config)

    def add(self, values, update):
        for key, value in (update or {}).items():
            adder = self.graph.adders.get(key)
            values[key] = adder(values[key], value) if adder and key in values else value

    def after(self, node, values) -> list[Send]:
        if choose := self.graph.choices.get(node):
            chosen = choose(values)
            return chosen if isinstance(chosen, list) else [Send(chosen, None)]
        return [Send(self.graph.edges[node], None)]

    async def ainvoke(self, start, config, **_):
        saved, answers = self.saved(config), []
        if isinstance(start, Command):
            answers, saved.interrupts = [start.resume], []
        elif start is not None:
            self.add(saved.values, start)
            saved.next = self.after(START, saved.values)
        for _turn in range(config["recursion_limit"]):
            if not saved.next:
                return dict(saved.values)
            jobs = saved.next
            try:
                done = await asyncio.gather(*(self.run(job, saved.values, answers) for job in jobs))
            except Paused as pause:
                saved.interrupts = [Interrupt(pause.args[0], uuid.uuid4().hex)]
                return {**saved.values, "__interrupt__": saved.interrupts}
            answers, values, coming = [], dict(saved.values), []
            for _job, update in done:
                self.add(values, update.update if isinstance(update, Command) else update)
            for job, update in done:
                for send in [Send(update.goto, None)] if isinstance(update, Command) else self.after(job.node, values):
                    # Several specialists lead back to one node, and it runs once.
                    if send.node != END and (send.arg is not None or send.node not in [c.node for c in coming]):
                        coming.append(send)
            saved.values, saved.next = values, coming
        raise RuntimeError("The team went round in circles")

    async def run(self, job, values, answers):
        answer_for.set(answers)
        return job, await self.graph.nodes[job.node](job.arg if job.arg is not None else dict(values))
