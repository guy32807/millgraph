"""Reads what three systems know, and turns it into one graph.

The planning system (erp), the shop floor (mes) and quality (qms) each have their own names for things. Everything
they say goes into a named graph of its own, so we can always tell who said it.
"""

import csv
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from rdflib import RDF, RDFS, Dataset, Literal, Namespace
from rdflib.graph import Graph as RdfGraph
from rdflib.namespace import OWL

from .graph import ID, NS

MG = Namespace(NS)
THING = Namespace(ID)
SOURCE = Namespace("https://millgraph.example/source/")
LEGAL_FORMS = {"gmbh", "ltd", "limited", "inc", "ab", "llc"}


@dataclass
class Sources:
    data: Dataset
    unmatched: list[str] = field(default_factory=list)  # vendors that a person must match


def rows(file: Path) -> Iterator[dict[str, str]]:
    with file.open(newline="") as f:
        yield from csv.DictReader(f)


def same_name(name: str) -> str:
    """'Tamar Metals Limited' and 'TAMAR METALS LTD' are one company. The legal form doesn't tell them apart."""
    return " ".join(w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in LEGAL_FORMS)


def day(text: str) -> Literal:
    return Literal(date.fromisoformat(text))


def number(text: str) -> Literal:
    return Literal(int(text))


def read(folder: Path) -> Sources:
    out = Sources(Dataset(default_union=True))
    erp(out.data.graph(SOURCE["erp"]), folder / "erp")
    mes(out.data.graph(SOURCE["mes"]), folder / "mes")
    out.unmatched = qms(out.data.graph(SOURCE["qms"]), folder)
    return out


def erp(g: RdfGraph, folder: Path) -> None:
    for r in rows(folder / "suppliers.csv"):
        g += [
            (THING[r["id"]], RDF.type, MG.Supplier),
            (THING[r["id"]], RDFS.label, Literal(r["name"])),
        ]
    for r in rows(folder / "parts.csv"):
        g += [
            (THING[r["number"]], RDF.type, MG[r["kind"]]),
            (THING[r["number"]], RDFS.label, Literal(r["name"])),
        ]
    for r in rows(folder / "bom.csv"):
        g.add((THING[r["parent"]], MG.contains, THING[r["child"]]))
    for r in rows(folder / "lots.csv"):
        lot = THING[r["lot"]]
        g += [
            (lot, RDF.type, MG.Lot),
            (lot, MG.ofPart, THING[r["part"]]),
            (lot, MG.suppliedBy, THING[r["supplier"]]),
            (lot, MG.received, day(r["received"])),
            (lot, MG.onHand, number(r["on_hand"])),
        ]
    for r in rows(folder / "purchases.csv"):
        po = THING[r["po"]]
        g += [
            (po, RDF.type, MG.PurchaseOrder),
            (po, MG.ofPart, THING[r["part"]]),
            (po, MG.suppliedBy, THING[r["supplier"]]),
            (po, MG.quantity, number(r["qty"])),
            (po, MG.due, day(r["due"])),
        ]
    for r in rows(folder / "orders.csv"):
        order = THING[r["order"]]
        g += [
            (order, RDF.type, MG.Order),
            (order, MG.customer, Literal(r["customer"])),
            (order, MG.ofPart, THING[r["part"]]),
            (order, MG.quantity, number(r["qty"])),
            (order, MG.due, day(r["due"])),
            (order, MG.programme, Literal(r["programme"])),
            (order, MG.state, Literal(r["status"])),
        ]
    for i, r in enumerate(rows(folder / "alternates.csv"), 1):
        approval = THING[f"approval-{i}"]
        g += [
            (approval, MG.replaces, THING[r["part"]]),
            (approval, MG["with"], THING[r["alternate"]]),
            (approval, MG.programme, Literal(r["programme"])),
            (approval, MG.document, THING[r["document"]]),
        ]


def mes(g: RdfGraph, folder: Path) -> None:
    for r in rows(folder / "work_centers.csv"):
        g += [
            (THING[r["id"]], RDF.type, MG.WorkCenter),
            (THING[r["id"]], RDFS.label, Literal(r["name"])),
            (THING[r["id"]], MG.hoursPerDay, number(r["hours_per_day"])),
        ]
    for r in rows(folder / "capabilities.csv"):
        g.add((THING[r["center"]], MG.qualifiedFor, THING[r["part"]]))
    for r in rows(folder / "work_orders.csv"):
        wo = THING[r["id"]]
        g += [
            (wo, RDF.type, MG.WorkOrder),
            (wo, MG.makes, THING[r["part"]]),
            (wo, MG.quantity, number(r["qty"])),
            (wo, MG.at, THING[r["center"]]),
            (wo, MG.start, day(r["start"])),
            (wo, MG.hours, number(r["hours"])),
            (wo, MG.state, Literal(r["state"])),
        ]
        if r["order"]:
            g.add((wo, MG.delivers, THING[r["order"]]))
        if r["made_lot"]:
            lot = THING[r["made_lot"]]
            g += [
                (wo, MG.produced, lot),
                (lot, RDF.type, MG.Lot),
                (lot, MG.ofPart, THING[r["part"]]),
                (lot, MG.onHand, number(r["made_on_hand"])),
            ]
    for i, r in enumerate(rows(folder / "uses.csv"), 1):
        use = THING[f"use-{i}"]
        g += [
            (use, RDF.type, MG.Use),
            (use, MG.by, THING[r["work_order"]]),
            (use, MG["from"], THING[r["source"]]),
            (use, MG.quantity, number(r["qty"])),
            (THING[r["source"]], MG.usedIn, THING[r["work_order"]]),
        ]


def qms(g: RdfGraph, folder: Path) -> list[str]:
    ours = {same_name(r["name"]): r["id"] for r in rows(folder / "erp/suppliers.csv")}
    confirmed = {r["code"]: r["supplier"] for r in rows(folder / "qms/confirmed_matches.csv")}
    unmatched = []
    for r in rows(folder / "qms/vendors.csv"):
        vendor = THING[r["code"]]
        g.add((vendor, RDFS.label, Literal(r["name"])))
        # An exact match, or one that a person has confirmed. A name that is only similar is never matched by itself.
        if supplier := confirmed.get(r["code"]) or ours.get(same_name(r["name"])):
            g.add((vendor, OWL.sameAs, THING[supplier]))
        else:
            unmatched.append(f"{r['code']} {r['name']}")
    for r in rows(folder / "qms/certificates.csv"):
        cert = THING[r["id"]]
        g += [
            (cert, RDF.type, MG.Certificate),
            (cert, MG.covers, THING[r["lot"]]),
            (cert, MG.issuedBy, THING[r["vendor"]]),
            (cert, MG.test, Literal(r["test"])),
            (cert, MG.result, Literal(r["result"])),
        ]
    for file in sorted((folder / "qms/documents").glob("*.md")):
        _, head, body = file.read_text().split("---\n", 2)
        meta = dict(line.split(": ", 1) for line in head.splitlines())
        doc = THING[meta["id"]]
        g += [
            (doc, RDF.type, MG.Document),
            (doc, RDFS.label, Literal(meta["title"])),
            (doc, MG.text, Literal(body.strip())),
        ]
        for about in meta["about"].split():
            g.add((doc, MG.about, THING[about]))
    return unmatched
