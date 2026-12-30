"""Measures the team on cases with known answers. The answers were worked out by hand, not taken from the code.

    uv run python -m millgraph.evals                                   # the fixed rules
    uv run python -m millgraph.evals --model ollama:gpt-oss:20b        # a real model, on this machine
    uv run python -m millgraph.evals --model ollama:gpt-oss:20b --mode solo --only "bad heat"

Each case gets a new factory in memory, so nothing on the desk changes.
"""

import argparse
import asyncio
import json
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Literal

import httpx
from langgraph.checkpoint.memory import MemorySaver
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from . import partner
from .build import build
from .config import settings
from .db import make_pool
from .facts import Facts
from .graph import MemoryGraph
from .team import Mode, Setup, build_team
from .toolbox import Tools

# Dollars for a million tokens, read and written. A model on this machine costs electricity, which we don't count.
PRICES = {
    "anthropic:claude-opus-5-6": (4.0, 20.0),
    "anthropic:claude-haiku-5-5": (0.1, 0.5),
}
Outcome = Literal["solved", "asked", "handed over", "wrong"]


class Scenario(BaseModel):
    name: str
    tests: str
    notice: str
    event: tuple[str, list[str], date | None] | Literal["question"]
    hold: list[str] = []
    tell: list[str] = []
    cover: dict[str, list[str]] = {}
    move: dict[str, list[str]] = {}
    open: list[str] = []


class Result(BaseModel):
    name: str
    outcome: Outcome
    why: list[str] = []
    seconds: float
    tokens: int = 0
    written: int = 0
    drafts: int = 0
    rescued: list[str] = []
    tools: int = 0
    refused: int = 0  # tool calls that failed or weren't allowed


def scenarios() -> list[Scenario]:
    return [Scenario(**s) for s in json.loads((Path(__file__).parent / "scenarios.json").read_text())]


def differences(s: Scenario, state: dict[str, Any]) -> list[str]:
    """How a finished proposal differs from the right answer."""
    event, proposal = state["event"], state["proposal"]
    if s.event == "question":
        return ["It should have asked a person."]
    wrong = []
    kind, subjects, until = s.event
    if (event["kind"], sorted(event["subjects"])) != (kind, sorted(subjects)) or (
        until and event["until"] != str(until)
    ):
        wrong.append(f"It understood {event['kind']} {event['subjects']} {event['until']}.")
    found: dict[str, Any] = defaultdict(list)
    names = {q["id"]: f"quote {q['supplier']}" for q in state.get("quotes", [])}
    for a in proposal["actions"]:
        found[a["kind"]].append(a)
    for title, want, got in (
        ("hold", s.hold, [a["lot"] for a in found["hold_lot"]]),
        ("tell", s.tell, [a["order"] for a in found["tell_customer"]]),
        ("leave open", s.open, [p["about"] for p in proposal["open_points"]]),
        ("cover", s.cover, [a["work_order"] for a in found["use_lot"] + found["buy"]]),
        ("move", s.move, [a["work_order"] for a in found["move"]]),
    ):
        if set(want) != set(got):
            wrong.append(f"Should {title} {sorted(want)}, but has {sorted(set(got))}.")
    for a in found["use_lot"] + found["buy"]:
        source = a["lot"] or names.get(a["quote"], a["quote"])
        if source not in s.cover.get(a["work_order"], [source]):
            wrong.append(f"{a['work_order']} must not use {source}.")
    for a in found["move"]:
        if a["center"] not in s.move.get(a["work_order"], [a["center"]]):
            wrong.append(f"{a['work_order']} must not move to {a['center']}.")
    return wrong


async def run(s: Scenario, model: Any = "", mode: Mode = "team", watch: bool = False) -> Result:
    graph, calls = MemoryGraph(), []
    await build(graph)

    async def say(who: str, kind: str, text: str, **data: Any) -> None:
        if kind == "tool":
            calls.append(data["ok"])
        if watch:
            details = json.dumps(
                data.get("args") or data.get("assignments") or data.get("problems") or data.get("finding") or ""
            )
            print(f"  {who:<11}{kind:<10}{text[:160]}  {details[:600]}", flush=True)

    tools = Tools(graph, httpx.ASGITransport(partner.app()))
    team = build_team(
        Setup(Facts(graph), tools, say, settings.today, settings.case_tokens, model),
        MemorySaver(),
        mode,
    )
    config: Any = {"configurable": {"thread_id": "eval"}, "recursion_limit": 60}
    started = time.perf_counter()
    state = await team.ainvoke({"notice": s.notice}, config)
    pause = state["__interrupt__"][0].value["kind"] if state.get("__interrupt__") else None
    why: list[str] = []
    if pause == "question":
        outcome: Outcome = "solved" if s.event == "question" else "asked"
        why = [] if s.event == "question" else [state["event"]["question"]]
    elif pause == "approval":
        why = differences(s, state)
        outcome = "wrong" if why else "solved"
    else:
        outcome, why = "handed over", state.get("problems", [])
    return Result(
        name=s.name,
        outcome=outcome,
        why=why,
        seconds=round(time.perf_counter() - started, 1),
        tokens=state.get("used", 0),
        written=state.get("written", 0),
        drafts=state.get("drafts", 0),
        rescued=state.get("rescued", []),
        tools=len(calls),
        refused=calls.count(False),
    )


def cost(model: str, results: list[Result]) -> float | None:
    if not model or model.startswith("ollama:"):
        return 0.0
    if model not in PRICES:
        return None
    read, write = PRICES[model]
    return sum((r.tokens - r.written) * read + r.written * write for r in results) / 1e6


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="", help="empty for the fixed rules")
    parser.add_argument("--mode", choices=["team", "solo"], default="team")
    parser.add_argument("--only", help="the name of one case")
    parser.add_argument("--watch", action="store_true", help="print every step")
    parser.add_argument("--save", action="store_true", help="show the run on the Evaluations page")
    parser.add_argument(
        "--at-least",
        type=float,
        default=0,
        help="fail below this share of solved cases",
    )
    args = parser.parse_args()
    results = []
    for s in scenarios():
        if args.only in (None, s.name):
            r = await run(s, args.model, args.mode, args.watch)
            results.append(r)
            extra = f"  helped by the rules: {', '.join(r.rescued)}" if r.rescued else ""
            print(
                f"{r.outcome:<12}{r.name:<30}{r.seconds:>7.1f}s{r.tokens:>9} tokens{extra}",
                flush=True,
            )
            for line in r.why:
                print(f"{'':<14}{line}")
    if not results:
        raise SystemExit("There is no such case.")
    solved = sum(r.outcome == "solved" for r in results) / len(results)
    wrong = sum(r.outcome == "wrong" for r in results)
    price = cost(args.model, results)
    print(
        f"\n{solved:.0%} solved, {wrong} wrong proposals reached a person, cost {'unknown' if price is None else f'${price:.2f}'}"
    )
    if args.save:
        async with make_pool(size=1) as pool, pool.connection() as db:
            await db.execute(
                "INSERT INTO eval_runs (model, mode, results) VALUES (%s, %s, %s)",
                [args.model, args.mode, Jsonb([r.model_dump() for r in results])],
            )
    # Asking or handing over costs time. A wrong proposal that looks right can cost much more, so none is allowed.
    if args.at_least and (solved < args.at_least or wrong):
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
