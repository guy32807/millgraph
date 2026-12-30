"""Who is asking. In a company, the identity provider does this. Here, three practice people sign in without a password."""

import hashlib
import hmac
import time
from typing import Annotated, Literal

from fastapi import Cookie, Depends, HTTPException
from pydantic import BaseModel

from .config import settings

HOURS = 8


class Person(BaseModel):
    id: str
    name: str
    title: str
    role: Literal["planner", "approver"]


PEOPLE = {
    p.id: p
    for p in (
        Person(id="priya", name="Priya", title="Supply planner", role="planner"),
        Person(id="tom", name="Tom", title="Quality lead", role="approver"),
        Person(id="nadia", name="Nadia", title="Plant manager", role="approver"),
    )
}


def sign(text: str) -> str:
    return hmac.new(settings.secret.encode(), f"session:{text}".encode(), hashlib.sha256).hexdigest()


def session_for(person: str) -> str:
    text = f"{person}.{int(time.time()) + HOURS * 3600}"
    return f"{text}.{sign(text)}"


def signed_in(session: Annotated[str, Cookie(alias="millgraph")] = "") -> Person:
    text, _, signature = session.rpartition(".")
    person, _, until = text.partition(".")
    genuine = hmac.compare_digest(signature.encode(), sign(text).encode())
    if not genuine or person not in PEOPLE or int(until) < time.time():
        raise HTTPException(401, "Choose who you are first.")
    return PEOPLE[person]


SignedIn = Annotated[Person, Depends(signed_in)]
