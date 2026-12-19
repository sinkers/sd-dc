"""Tests use the synthetic example only. Run: python3 -m pytest site-placement/tests -q"""
import collections
import copy
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import placement as P  # noqa: E402

PROJECT = os.path.join(os.path.dirname(HERE), "example", "project.json")


@pytest.fixture(scope="module")
def model():
    return P.Model(PROJECT)


@pytest.fixture()
def layout():
    return P.load(os.path.join(os.path.dirname(PROJECT), "layout.json"))


def row(res, rid):
    return next(r for r in res["rows"] if r["id"] == rid)


def test_example_passes_every_rule(model, layout):
    res = model.evaluate(layout)
    assert res["verdict"] == "PASS", [(r["id"], r["measured"]) for r in res["rows"] if r["result"] != "PASS"]
    assert sorted(res["install_order"]) == sorted(layout["items"])


def test_every_rule_type_is_documented_and_implemented():
    for t in P.RULE_TYPES:
        assert hasattr(P.Model, "r_" + t)


def test_clearance_is_the_true_gap(model, layout):
    # generator body is 8,000 x 3,000 centred on y; the hall south wall is at y = 28,000
    layout["items"]["GEN1"].update(x=20000, y=28000 - 3000 - 1500)
    res = model.evaluate(layout)
    assert row(res, "X-05")["detail"]["worst"] == pytest.approx(3000)
    assert row(res, "X-05")["result"] == "PASS"
    layout["items"]["GEN1"]["y"] += 1
    res = model.evaluate(layout)
    assert row(res, "X-05")["result"] == "FAIL" and res["verdict"] == "FAIL"


def test_rotation_swaps_the_footprint(model, layout):
    layout["items"]["U1"]["rot"] = 90
    g = model.evaluate(layout)["geometry"]["items"]["U1"]["body"]
    assert (g[2] - g[0], g[3] - g[1]) == (3000, 12000)


def test_ports_rotate_with_the_item(model):
    it = P.Item("u", dict(type="UNIT", x=0, y=0, rot=90), model.cat)
    assert it.port("in")[:2] == pytest.approx((-1000, -5000))


def test_wall_relaxes_a_separation(model, layout):
    layout["items"]["U1"].update(x=38000, y=8000)   # unit body east face at 44,000; transformer tank west face at 49,000
    assert row(model.evaluate(layout), "X-04")["result"] == "FAIL"
    layout["walls"] = [[45000, 3000, 45000, 13000]]
    assert row(model.evaluate(layout), "X-04")["result"] == "PASS"


def test_overlap_and_boundary_are_caught(model, layout):
    layout["items"]["CH1"].update(x=30000, y=18000)
    assert row(model.evaluate(layout), "X-01")["result"] == "FAIL"
    layout["items"]["CH1"].update(x=59500, y=20000)
    assert row(model.evaluate(layout), "X-02")["result"] == "FAIL"


def test_route_needs_the_full_width(model, layout):
    # wall off the door with two units leaving a 3,000 gap: narrower than the 4,000 route
    layout["items"]["U1"].update(x=6300, y=22000)
    layout["items"]["U2"] = dict(type="UNIT", x=21900, y=22000)
    layout["items"]["U3"] = dict(type="UNIT", x=34500, y=22000)
    layout["items"]["U4"] = dict(type="UNIT", x=47100, y=22000)
    layout["items"]["U5"] = dict(type="UNIT", x=56700, y=22000, rot=90, size=dict(body=[6000, 3000], plinth=[6600, 6600]))
    res = model.evaluate(layout)
    assert row(res, "X-12")["result"] == "FAIL"
    for k in ("U2", "U3", "U4", "U5"):
        del layout["items"][k]
    layout["items"]["U1"].update(x=30000, y=18000)
    assert row(model.evaluate(layout), "X-12")["result"] == "PASS"


def test_face_zone_follows_rotation(model, layout):
    # radiator is the -x face; turned 180 it faces east, into the unit
    layout["items"]["GEN1"].update(x=18000, y=18000, rot=180)
    assert row(model.evaluate(layout), "X-09")["result"] == "MISS"
    layout["items"]["GEN1"]["rot"] = 0
    assert row(model.evaluate(layout), "X-09")["result"] == "PASS"


def test_stack_rule_and_levels(model, layout):
    layout["items"]["CH1"].update(x=30000, y=18000, on="U1")
    res = model.evaluate(layout)
    assert row(res, "X-16")["result"] == "MISS"
    assert res["geometry"]["items"]["CH1"]["z0"] == 4000 + 600
    assert row(res, "X-01")["result"] == "PASS"   # a stacked item does not occupy ground


def test_crane_fails_when_nothing_can_be_reached(model, layout):
    rules = copy.deepcopy(model.rules)
    try:
        next(r for r in model.rules["rules"] if r["type"] == "crane")["default_radius"] = 1000
        for t in model.cat.values():
            t["_lift"], t["lift"] = t.get("lift"), {"radius": 1000}
        assert row(model.evaluate(layout), "X-14")["result"] == "MISS"
    finally:
        model.rules = rules
        for t in model.cat.values():
            t["lift"] = t.pop("_lift")


def test_link_length_and_cost(model, layout):
    res = model.evaluate(layout)
    pipe = next(x for x in res["links"] if x["kind"] == "pipe")
    # chiller port: centre (46,000, 20,000) turned 90 -> (46,000, 22,500, 1,000); skid centre (15,000, 25,250, 1,500)
    assert pipe["length_m"] == pytest.approx((31000 + 2750 + 500) / 1000, abs=0.05)
    assert pipe["cost"] == pytest.approx(pipe["length_m"] * 300 * 2, rel=0.01)
    feeder = next(x for x in res["links"] if x["name"].startswith("TX1 > U1"))
    assert feeder["conductor_kg"] == pytest.approx(feeder["length_m"] * 12 * 500 * 0.00896, rel=0.01)
    straight = (abs(50000 - 25000) + abs(8000 - 19000) + 3000 + 1000) / 1000
    assert straight - 1.0 <= feeder["length_m"] <= straight + 12


def test_search_improves_and_logs_every_test(model, tmp_path):
    spec = P.load(os.path.join(os.path.dirname(PROJECT), "search.json"))
    log = P.Log(str(tmp_path))
    start, _ = P.render(spec, {k: d.get("start", d.get("choices", [0])[0]) for k, d in spec["variables"].items()})
    before = P.score(model.evaluate(start))
    values, lay, res, tid = P.search(model, spec, log, "anneal", iters=40, seed=1, quiet=True)
    assert P.score(res) <= before
    lines = open(log.csv).read().strip().splitlines()
    assert len(lines) - 1 == log.n == sum(1 for _ in open(log.jsonl))
    assert json.loads(open(log.jsonl).readline())["layout"]["items"]


def test_expressions_are_arithmetic_only():
    assert P.expr("=a * 2 + (1 if a > 1 else 0)", {"a": 2}) == 5
    with pytest.raises(Exception):
        P.expr("=__import__('os')", {})


# ---------------------------------------------------------------- ontology
EXPLICIT = [
    {"kind": "feeder", "from": "TX1.lv", "to": "U1.in"}, {"kind": "feeder", "from": "GEN1.lv", "to": "U1.in"},
    {"kind": "feeder", "from": "U1.out", "to": "@inlet"}, {"kind": "pipe", "from": "CH1.pipe", "to": "#pump skid"},
]


def member(name, x, y, group=None):
    return (name, name, (x, y), group, None)


def test_ontology_links_match_hand_written_links(model, layout):
    generated = model.evaluate(layout)
    by_hand = model.evaluate(dict(layout, ontology_links=False, links=EXPLICIT))
    assert len(generated["links"]) == 4
    assert generated["cost"]["total"] == by_hand["cost"]["total"]
    assert row(generated, "X-17")["result"] == "PASS"


def test_ontology_rule_fails_when_a_member_is_missing(model, layout):
    del layout["items"]["GEN1"]
    r = row(model.evaluate(layout), "X-17")
    assert r["result"] == "FAIL" and "no Generator" in r["measured"]


def test_ontology_rule_fails_when_one_to_one_cannot_pair(model, layout):
    layout["items"]["TX2"] = dict(layout["items"]["TX1"], x=layout["items"]["TX1"]["x"] - 40000)
    res = model.evaluate(layout)
    r = row(res, "X-17")
    assert r["result"] == "FAIL" and "TX2 has no Power unit" in r["measured"]
    assert [x["name"] for x in res["links"] if x["name"].startswith("TX")] == ["TX1 > U1 feeder"]   # the nearer one is paired


def test_ontology_rule_fails_without_an_ontology(model, layout):
    r = row(model.evaluate(dict(layout, ontology_links=False)), "X-17")
    assert r["result"] == "FAIL"


def test_pairing_nearest_balanced_and_all():
    A = [member(f"a{i}", x, 0) for i, x in enumerate((0, 1, 2, 9))]
    B = [member("b0", 0, 0), member("b1", 10, 0)]
    assert P.Model._pair(A, B, "N:1", "nearest") == [(0, 0), (1, 0), (2, 0), (3, 1)]
    assert sorted(P.Model._pair(A, B, "N:1", "balanced")) == [(0, 0), (1, 0), (2, 1), (3, 1)]
    assert sorted(P.Model._pair(B, A, "1:N", "nearest")) == [(0, 0), (0, 1), (0, 2), (1, 3)]
    assert len(P.Model._pair(A, B, "N:M", "nearest")) == 8
    assert P.Model._pair(A[:2], B, "1:1", "nearest") == [(0, 0), (1, 1)]


def test_pairing_keeps_to_groups():
    A = [member("a0", 0, 0, "x"), member("a1", 1, 0, "y")]
    B = [member("b0", 0, 0, "y"), member("b1", 50, 0, "x")]
    assert P.Model._pair(A, B, "N:1", "nearest") == [(0, 1), (1, 0)]
    assert P.Model._pair(A, [B[0]], "1:1", "nearest") == [(1, 0)]


def test_unknown_class_in_a_relation_is_rejected(tmp_path):
    import shutil
    d = tmp_path / "p"
    shutil.copytree(os.path.dirname(PROJECT), d)
    o = P.load(d / "ontology.json")
    o["relations"][0]["to"] = "Nothing"
    json.dump(o, open(d / "ontology.json", "w"))
    with pytest.raises(ValueError):
        P.Model(str(d / "project.json"))


def test_missing_port_is_reported(model, layout):
    onto = copy.deepcopy(model.onto)
    model.onto["relations"][0]["from_port"] = "nope"
    try:
        r = row(model.evaluate(layout), "X-17")
    finally:
        model.onto = onto
    assert r["result"] == "FAIL" and "no port 'nope'" in r["measured"]


# ---------------------------------------------------------------- the 50 MW example
BIG = os.path.join(os.path.dirname(HERE), "example-gb300-50mw")


def test_50mw_example_passes_and_every_link_comes_from_the_ontology():
    m = P.Model(os.path.join(BIG, "project.json"))
    lay = P.load(os.path.join(BIG, "layout-B-inline.json"))
    assert "links" not in lay
    res = m.evaluate(lay)
    assert res["verdict"] == "PASS"
    assert len(res["links"]) == 172 and all(x["length_m"] is not None for x in res["links"])
    pairs = {x["relation"]: x["pairs"] for x in res["ontology"]}
    assert ["TX-N7", "PT-N7"] in pairs["Transformer > Power train (LV 5,000 A)"]
    assert collections.Counter(q for _, q in pairs["Dry cooler > Facility water pump plant (Facility water)"]) == {f"HTP-{e}{g}": 6 for e in "WE" for g in (1, 2, 3)}
    del lay["items"]["GEN-N7"]
    r = row(m.evaluate(lay), "G-03")
    assert r["result"] == "FAIL" and "PT-N7 has no Generator" in r["measured"]


# ---------------------------------------------------------------- IndustroML ontology documents
import industroml_ontology as IO  # noqa: E402
import ontology_diagram  # noqa: E402


def big_models(tmp_path):
    """The 50 MW example twice: as shipped (IndustroML ontology) and with the legacy ontology.json."""
    proj = P.load(os.path.join(BIG, "project.json"))
    assert proj["ontology"] == "ontology.industroml.json"
    legacy = {k: (os.path.join(BIG, v) if isinstance(v, str) else v) for k, v in proj.items()}
    legacy["ontology"] = os.path.join(BIG, "ontology.json")
    path = tmp_path / "legacy-project.json"
    path.write_text(json.dumps(legacy))
    return P.Model(os.path.join(BIG, "project.json")), P.Model(str(path))


def test_industroml_and_legacy_ontologies_give_the_same_result(tmp_path):
    new, old = big_models(tmp_path)
    assert IO.is_industroml(P.load(os.path.join(BIG, "ontology.industroml.json")))
    assert not IO.is_industroml(P.load(os.path.join(BIG, "ontology.json")))
    lay = P.load(os.path.join(BIG, "layout-B-inline.json"))
    a, b = new.evaluate(lay), old.evaluate(lay)
    assert len(a["links"]) == len(b["links"]) == 172
    assert a["links"] == b["links"]
    assert a["ontology"] == b["ontology"]
    assert a["cost"]["total"] == b["cost"]["total"]
    assert row(a, "G-03")["measured"] == row(b, "G-03")["measured"] == "13 relations hold, 364 connections"
    assert [r["result"] for r in a["rows"]] == [r["result"] for r in b["rows"]]
    for v in ("electrical", "mechanical", "data"):
        assert ontology_diagram.dot(IO.to_legacy(P.load(os.path.join(BIG, "ontology.industroml.json"))), v) == \
            ontology_diagram.dot(P.load(os.path.join(BIG, "ontology.json")), v)


DOC = {"meta": {"format": "IndustroML-Ontology", "version": "0.2"},
       "classes": [{"id": "tx", "name": "Transformer", "kinds": ["transformer"], "where": "yard"},
                   {"id": "skid", "name": "Pump skid", "points": ["pump skid", "inlet"], "min": 1},
                   {"id": "pumps", "kinds": ["pump"], "labels": ["fw"]}],
       "relations": [{"id": "r1", "domain": "electrical", "from": "tx", "to": "skid", "multiplicity": "N:1", "assign": "ordinal",
                      "type": "cable", "medium": "ac_lv_3ph", "kind": "feeder", "service": "feeder", "from_port": "lv"},
                     {"id": "r2", "domain": "mechanical", "from": "pumps", "to": "skid", "multiplicity": "N:M",
                      "kind": "pipe", "routed": False}]}


def test_adapter_maps_an_industroml_document():
    site = {"points": {"inlet": [0, 0]}, "fixed": [{"name": "pump skid", "rect": [0, 0, 1, 1]}]}
    o = IO.to_legacy(copy.deepcopy(DOC), site)
    assert o["classes"]["Transformer"] == {"where": "yard", "match": [{"kinds": ["transformer"], "labels": []}]}
    assert o["classes"]["Pump skid"] == {"min": 1, "points": ["inlet"], "fixed": ["pump skid"]}
    assert o["classes"]["pumps"]["match"] == [{"kinds": ["pump"], "labels": ["fw"]}]
    r1, r2 = o["relations"]
    assert (r1["view"], r1["from"], r1["to"], r1["assign"], r1["kind"]) == ("electrical", "Transformer", "Pump skid", "order", "feeder")
    assert "id" not in r1 and r1["industroml"]["id"] == "r1"
    assert "kind" not in r2   # routed: false is recorded and checked only


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["meta"].update(version="0.1"), "0.2 or later"),
    (lambda d: d["meta"].update(format="IndustroML"), "not an IndustroML ontology"),
    (lambda d: d["relations"][0].update(to="nowhere"), "not defined"),
    (lambda d: d["relations"][0].update(assign="explicit"), "not supported"),
    (lambda d: d["classes"][0].update(containers=["HALL"]), "not supported"),
])
def test_adapter_rejects_what_it_cannot_honour(mutate, expect):
    d = copy.deepcopy(DOC)
    mutate(d)
    with pytest.raises(ValueError, match=expect):
        IO.to_legacy(d)


def test_kind_and_label_select_by_catalogue_kind_and_tags(tmp_path):
    new, _ = big_models(tmp_path)
    L = new.build(P.load(os.path.join(BIG, "layout-B-inline.json")))
    fw = [m[0] for m in new.members(L, "Facility water pump plant")]
    chw = [m[0] for m in new.members(L, "Chilled water pump plant")]
    assert len(fw) == 6 and all(x.startswith("HTP") for x in fw)
    assert chw == ["LTP-1", "LTP-2"]
