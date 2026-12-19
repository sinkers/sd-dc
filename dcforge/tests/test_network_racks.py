"""Network racks by tier and scope (racks[].network) and the hall's physical row-length limit (TOOLKIT.md section 4).

    DCFORGE_DATA=<dcforge-data checkout> python3 -m pytest dcforge/tests/test_network_racks.py
"""
import os
import pathlib
import sys
from collections import Counter, defaultdict

import pytest

CODE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE / "tools"))

from refarch import cabling, core, paths  # noqa: E402

try:
    DATA = paths.data_root()
except paths.DataNotFound:
    DATA = None

pytestmark = pytest.mark.skipif(DATA is None, reason="set DCFORGE_DATA to a dcforge-data checkout")

# (arch, nodes, node): per-SU leaves (XDR, 4 SUs, leaf pairs straddling SU boundaries), rail-optimised blocks that
# span SUs (ERA HGX 128 nodes = two 16-SU pods; ERA GB300 NVL72 4 racks), and a small cluster that fits one rack
CASES = [("nvidia-dgx-superpod-b300-xdr", 288, None), ("nvidia-enterprise-ra-hgx-b300", 128, None),
         ("nvidia-enterprise-ra-gb300-nvl72", 4, None), ("nvidia-dgx-superpod-gb300", 16, None),
         ("nvidia-enterprise-ra-rtx-pro-2-8-5-200", 16, None)]


@pytest.fixture(scope="module")
def cat():
    os.environ.pop("DCFORGE_PROJECT", None)
    os.environ.pop("REFARCH_PROJECT", None)
    from refarch.catalogue import load_catalogue
    return load_catalogue(with_compat=False, project=False)


@pytest.fixture(scope="module")
def layouts(cat):
    out = {}
    for arch, n, node in CASES:
        req = {"arch": arch, "nodes": n, "cabling": {"placement": {"iters": 400}}}
        if node:
            req["node"] = node
        out[(arch, n)] = core.generate(req, cat)
    return out


def switch_sus(lay):
    """Per switch device: Counter of SU -> node links, from the layout's own cables (not from the generator's plan)."""
    dev = {d["id"]: d for d in lay["devices"]}
    fr = lay["fabric_roles"]
    links = defaultdict(Counter)
    for c in lay["cables"]:
        if c["kind"] != "data" or c.get("fabric") == "oob":
            continue
        for a, b in ((c["a"], c["b"]), (c["b"], c["a"])):
            da, db = dev[a], dev[b]
            if (da["role"] == "gpu-node" or da.get("parent")) and db["role"] in fr and da.get("su"):
                links[b][da["su"]] += 1
    return links


def rack_switches(lay, r):
    fr = lay["fabric_roles"]
    return [d for d in lay["devices"] if d.get("rack") == r["id"] and d["role"] in fr]


@pytest.mark.parametrize("case", [c[:2] for c in CASES])
def test_every_switch_is_in_a_labelled_network_rack(layouts, case):
    lay = layouts[case]
    fr = lay["fabric_roles"]
    racks = {r["id"]: r for r in lay["racks"]}
    for d in lay["devices"]:
        if d["role"] in fr:
            net = racks[d["rack"]].get("network")
            assert net, f"{d['id']} ({d['role']}) is in {d['rack']}, which has no network block"
            assert d["role"] in net["roles"]
            assert fr[d["role"]]["fabric"] in net["fabrics"]
    for r in lay["racks"]:
        net = r.get("network")
        if not net:
            continue
        assert net["tier"] in ("leaf", "spine", "core", "mixed") and net["scope"] in ("su", "pod", "cluster")
        assert r["title"] and r["title"].split(" · ")[0] in ("Leaf", "Spine", "Core", "Network")
        assert sum(net["roles"].values()) == len(rack_switches(lay, r))
    assert not [c for c in lay["checks"] if c["check"].startswith("network rack")], "planned SUs differ from wiring"


@pytest.mark.parametrize("case", [c[:2] for c in CASES])
def test_leaf_racks_hold_one_su_or_one_block(layouts, case):
    lay = layouts[case]
    fr = lay["fabric_roles"]
    links = switch_sus(lay)
    homes = defaultdict(set)
    for r in lay["racks"]:
        net = r.get("network") or {}
        if net.get("tier") != "leaf":
            continue
        for d in rack_switches(lay, r):
            sus = links.get(d["id"], Counter())
            assert fr[d["role"]]["tier"] == "leaf"
            assert set(sus) <= set(net["sus"]), (r["id"], d["id"])
            if net["scope"] == "su":
                # one SU: rail leaves serve exactly it; a leaf pair across an SU boundary sits with its majority SU
                assert net["su"] in sus and sus[net["su"]] == max(sus.values()), (r["id"], d["id"], dict(sus))
                if fr[d["role"]]["fabric_role"] == "compute":
                    assert set(sus) == {net["su"]}, (r["id"], d["id"], dict(sus))
            elif net["scope"] == "pod":
                assert len(net["sus"]) > 1 and set(sus) <= set(net["sus"])
            elif net["group"] != "all":  # the one rack of a small cluster holds every switch
                assert not sus, f"cluster leaf {d['id']} has node links {dict(sus)}"
            homes[net["group"]].add(net.get("su") if net["scope"] == "su" else tuple(net["sus"]))
        if net["scope"] == "su":
            assert r["su"] == net["su"], "assign_su and the network rack disagree"
    assert all(len(v) == 1 for v in homes.values()), homes


@pytest.mark.parametrize("case", [c[:2] for c in CASES])
def test_spine_racks_hold_no_leaves(layouts, case):
    lay = layouts[case]
    fr = lay["fabric_roles"]
    for r in lay["racks"]:
        net = r.get("network") or {}
        if net.get("tier") in ("spine", "core"):
            tiers = {fr[d["role"]]["tier"] for d in rack_switches(lay, r)}
            assert tiers == {net["tier"]}, (r["id"], tiers)
            assert net["scope"] == "cluster" and r["su"] is None and not net["sus"]


@pytest.mark.parametrize("case", [c[:2] for c in CASES])
def test_network_racks_respect_kw_cap_and_u(layouts, case):
    lay = layouts[case]
    for r in lay["racks"]:
        if not r.get("network"):
            continue
        t = r["totals"]
        occ = sum(s["ru"] for s in r["slots"] if s["role"] != "blank")
        assert occ <= r["rack_u"]
        n_sw = sum(r["network"]["roles"].values())
        if n_sw > 1:  # a single switch over the cap still gets a rack of its own
            assert t["packed_kw"] <= (r["power_limit_kw"] or 30) + 1e-6, (r["id"], t["packed_kw"])


def test_small_cluster_one_rack_labelled(layouts):
    lay = layouts[("nvidia-enterprise-ra-rtx-pro-2-8-5-200", 16)]
    net = [r for r in lay["racks"] if r.get("network")]
    assert len(net) == 1 and net[0]["network"]["group"] == "all" and net[0]["network"]["scope"] == "cluster"


def test_xdr_288_has_per_su_leaf_racks_and_spine_racks(layouts):
    lay = layouts[("nvidia-dgx-superpod-b300-xdr", 288)]
    net = [r["network"] for r in lay["racks"] if r.get("network")]
    assert sorted({n["su"] for n in net if n["scope"] == "su"}) == [1, 2, 3, 4]
    assert any(n["tier"] == "spine" for n in net)


def test_wiring_follows_node_leaf_links(cat):
    """wire_fabrics and network_groups share node_leaf_links: every node-to-leaf cable is one it yields."""
    lay = core.generate({"arch": "nvidia-dgx-superpod-b300-xdr", "nodes": 144, "optimise": False}, cat)
    arch = cat["architectures"]["nvidia-dgx-superpod-b300-xdr"]
    nodes = [d for d in lay["devices"] if d["role"] == "gpu-node"]
    idx = {d["id"]: i for i, d in enumerate(nodes)}
    for fab in arch["fabrics"]:
        leaves = sorted((d for d in lay["devices"] if d["role"] == fab["roles"]["leaf"]), key=lambda d: d["role_index"])
        want = {(nodes[i]["id"], p, leaves[li]["id"], lp) for i, p, li, lp, _ in
                core.node_leaf_links(fab, len(nodes), len(leaves), arch["su"]["nodes"])}
        got = {(c["a"], c["a_port"], c["b"], c["b_port"]) for c in lay["cables"]
               if c["fabric"] == fab["id"] and c["a"] in idx and c["b"] in {x["id"] for x in leaves}}
        assert want == got, fab["id"]


# ------------------------------------------------------------------ row length

LIQ = {"arch": "nvidia-dgx-superpod-b300-xdr", "nodes": 72, "node": "supermicro-sys-422gs-nb3rt-lcc",
       "cabling": {"placement": {"iters": 400}}}


def row_extent(lay, row):
    """Row length measured from the drawn positions: first rack to the last rack or CDU, plus both end clearances."""
    H = lay["hall"]
    racks = {r["id"]: r["position"] for r in lay["racks"]}
    cd = {c["id"]: c for c in H["cdus"]}
    xs = [(racks[i]["x_mm"], racks[i]["x_mm"] + racks[i]["w_mm"]) for i in row["racks"]] + \
         [(cd[c]["x_mm"], cd[c]["x_mm"] + cd[c]["w_mm"]) for c in row["cdus"]]
    return max(b for _, b in xs) - min(a for a, _ in xs) + 2 * H["row_end_clearance_mm"]


@pytest.mark.parametrize("hall", [{"max_row_length_mm": 9000}, {"max_row_length_mm": 9000, "row_end_clearance_mm": 600},
                                  {"max_row_length_mm": 7000, "racks_per_row": 16}])
def test_row_length_limit_respected_with_cdus(cat, hall):
    lay = core.generate(dict(LIQ, hall=hall), cat)
    H = lay["hall"]
    assert H["cdus"], "the liquid node should bring in-row CDUs"
    assert any(r["cdus"] for r in H["rows"])
    for row in H["rows"]:
        assert row["length_mm"] == pytest.approx(row_extent(lay, row))
        assert row["length_mm"] <= hall["max_row_length_mm"] + 1e-6, (row["id"], row["length_mm"])
    assert all(x["constrained_by"] == "max_row_length_mm" for x in H["row_split"])
    assert any(c["check"] == "hall: row length" and c["status"] == "OK" for c in lay["checks"])
    assert H["prov"]["row_end_clearance_mm"]["conf"] == ("user" if "row_end_clearance_mm" in hall else "allowance")


def test_count_rule_wins_when_stricter(cat):
    lay = core.generate(dict(LIQ, hall={"max_row_length_mm": 30000, "racks_per_row": 8}), cat)
    assert {x["constrained_by"] for x in lay["hall"]["row_split"]} == {"racks_per_row"}
    assert max(len(r["racks"]) for r in lay["hall"]["rows"]) == 8


def test_row_too_short_for_one_rack_fails(cat):
    lay = core.generate(dict(LIQ, hall={"max_row_length_mm": 1000}), cat)
    assert any(c["check"].startswith("hall: row ") and c["status"] == "FAIL" for c in lay["checks"])


def test_shape_search_honours_max_row_length(cat):
    req = dict(LIQ, hall={"max_row_length_mm": 9000})
    best, table = cabling.shape_search(req, cat, racks_per_row=[None, 8, 12, 16])
    assert len(table) == 4
    for row in table:
        assert row["over_length"] == 0 and row["longest_row_m"] <= 9.0
        assert row["racks_per_row_used"] <= (row["racks_per_row"] or 16)
    assert [r for r in table if r["racks_per_row"] == 16][0]["limited_by"] == "max_row_length_mm"
    assert sum(r["best"] for r in table) == 1
    assert all(r["length_mm"] <= 9000 for r in best["hall"]["rows"])
