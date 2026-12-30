import shutil
from datetime import date

import pytest

from millgraph.build import BadData, build
from millgraph.config import settings
from millgraph.documents import search
from millgraph.facts import NotFound, last_day
from millgraph.graph import MemoryGraph
from millgraph.sources import same_name


async def test_a_fault_is_followed_through_every_step(facts):
    trace = await facts.trace("L-4471")
    assert [x.id for x in trace.lots] == ["L-4471", "L-5101", "L-5103", "L-6001", "L-6002", "L-7001"]
    assert {x.id: x.state for x in trace.orders} == {
        "SO-9001": "shipped",
        "SO-9002": "open",
        "SO-9004": "open",
        "SO-9005": "open",
    }


async def test_a_lot_that_nobody_used_reaches_nothing(facts):
    trace = await facts.trace("L-4521")
    assert [x.id for x in trace.lots] == ["L-4521"] and not trace.orders


async def test_a_titanium_bar_is_also_a_material_and_a_part(graph):
    """Nobody wrote that down. It follows from the ontology."""
    kinds = {r["k"] for r in await graph.query("SELECT ?k { id:M-164 a ?k }")}
    assert {"TitaniumAlloy", "Material", "Part"} <= kinds
    said = await graph.query("SELECT ?k { GRAPH <https://millgraph.example/source/erp> { id:M-164 a ?k } }")
    assert [r["k"] for r in said] == ["TitaniumAlloy"]


async def test_two_names_for_one_supplier_dont_double_the_answers(facts):
    assert await facts.certificates("L-4530") == [
        {"id": "QC-8", "test": "dimension", "result": "pass", "issuer": "S-30"}
    ]
    assert len([x for x in await facts.lots("") if x.id == "L-4471"]) == 1


def test_names_of_companies():
    assert same_name("Tamar Metals Limited") == same_name("TAMAR METALS LTD")
    assert same_name("Corvid Steel") != same_name("Corvid Steel Services")


async def test_a_similar_name_is_left_to_a_person():
    found = await build(MemoryGraph())
    assert found.unmatched == ["V-850 Corvid Steel Services"]


async def test_free_means_not_promised_to_other_work(facts):
    lots = {x.id: x for x in await facts.stock("M-164")}
    assert (lots["L-4471"].on_hand, lots["L-4471"].free) == (60, 10)
    assert not lots["L-4490"].certified  # 200 kg on the shelf, and no certificate


@pytest.mark.parametrize(
    ("file", "old", "new", "says"),
    [
        ("erp/lots.csv", "2026-12-03,60", "2026-12-03,-5", "isn't negative"),
        ("mes/uses.csv", "WO-810,L-4471", "WO-810,L-9999", "that exists"),
        ("mes/work_orders.csv", "C-160,30,WC-10", "C-160,30,WC-11", "isn't qualified"),
    ],
)
async def test_impossible_data_is_never_published(tmp_path, file, old, new, says):
    shutil.copytree(settings.data, tmp_path / "data")
    path = tmp_path / "data" / file
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new))
    graph = MemoryGraph()
    with pytest.raises(BadData, match=says):
        await build(graph, tmp_path / "data")
    assert await graph.query("SELECT ?s { ?s ?p ?o } LIMIT 1") == []


async def test_text_from_an_agent_never_becomes_a_query(facts):
    for bad in ("L-1 } ; DROP ALL ; {", "L-4471> ?p ?o", "", "id:L-4471"):
        with pytest.raises(NotFound):
            await facts.trace(bad)
    assert await facts.find('x") } DROP ALL #') == []


async def test_search_stays_near_the_things_it_is_about(graph):
    found = await search(graph, "where may type B be used", ["PO-310"])
    assert found[0].id == "DOC-3"
    # The same words, asked about titanium, must not bring up seals.
    assert "DOC-3" not in [p.id for p in await search(graph, "where may type B be used", ["L-4471"])]


async def test_things_are_found_by_some_of_their_words(facts):
    """A model asks as people do: with too many words."""
    assert (await facts.find("Brandt Titanium 2026-12-03"))[0]["id"] == "S-10"
    assert {r["id"] for r in (await facts.find("the turning cell without the bar feeder"))[:2]} == {"WC-10", "WC-11"}
    assert (await facts.find("L-4471"))[0]["id"] == "L-4471"
    assert await facts.find('?" }') == []


async def test_an_empty_answer_says_where_to_look(facts):
    """A local model asked for December of the wrong year, and then made up an id."""
    found = await facts.deliveries("S-10", date(2026, 12, 3), date(2026, 12, 3))
    assert [r["lot"] for r in found] == ["L-4471"]
    with pytest.raises(NotFound, match="2026-12-16, 2026-12-03"):
        await facts.deliveries("S-10", date(2027, 12, 3), date(2027, 12, 3))


def test_weekends_dont_count():
    assert last_day(date(2027, 1, 25), 40, 8) == date(2027, 1, 29)
    assert last_day(date(2027, 1, 28), 24, 8) == date(2027, 2, 1)


async def test_center_options(facts):
    options = {o.center: o for o in await facts.center_options("WO-812", "WC-10", date(2027, 1, 25))}
    assert set(options) == {"WC-10"} and not options["WC-10"].on_time
    options = {o.center: o for o in await facts.center_options("WO-810", "WC-10", date(2027, 1, 25))}
    assert options["WC-11"].on_time and options["WC-11"].start == date(2027, 1, 13)
