"""The modular-site builder (tools/build_modular_site.py) and the live runtime on its output."""

import importlib.util
import json
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "build_modular_site.py"
spec_ = importlib.util.spec_from_file_location("build_modular_site", TOOL)
bms = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(bms)

RACK = {"max_kw": 142.0, "idle_kw": 42.6, "shelves": 8, "psus_per_shelf": 6, "psu_kw": 5.5}
SPEC = {
    "schema": "dtpower/modular-site@1", "id": "test", "title": "Test campus",
    "intake": {"sections": ["A", "B", "C"], "hv_v": 220000, "mv_v": 33000, "tx_kva": 60000, "tx_z_pct": 12.0},
    "module_types": {
        "big": {"label": "Big", "racks": 20, "rack": RACK, "support_kw": 150,
                "ptu": {"count": 8, "spare": 2, "kva": 2500, "battery_kw": 2250},
                "plant": [{"kind": "dry_cooler", "label": "Dry cooler", "count": 4, "duty_kw": 2500, "elec_kw": 60},
                          {"kind": "chiller", "label": "Chiller", "count": 2, "duty_kw": 500, "elec_kw": 140,
                           "where": "roof"}]},
        "small": {"label": "Small", "racks": 9, "rack": RACK, "support_kw": 70,
                  "ptu": {"count": 4, "spare": 1, "kva": 2500, "battery_kw": 2250},
                  "plant": [{"kind": "dry_cooler", "label": "Dry cooler", "count": 2, "duty_kw": 2500, "elec_kw": 60}]},
    },
    "buildings": [{"id": "BLD1", "x": 10, "y": 60, "w": 54, "h": 45, "bay_m": 12, "end_bay_m": 6, "end_bay": "east",
                   "yard_north_m": 50, "yard_south_m": 30, "modules": ["small", "big", "big", "small"]}],
    "house": {"groups": 1, "gens_per_group": 2, "kva": 2500},
    "site": {"w": 200, "h": 200, "substation": {"x": 120, "y": 2, "w": 60, "h": 50}},
    "profile": {"live": {"mech_pct": 8.0}, "view": {"mv_v": 33000, "trip_tx": "TX-HV-A"}},
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    g, p = bms.build(SPEC)
    f = tmp_path_factory.mktemp("site") / "test.json"
    f.write_text(json.dumps(g))
    return g, p, f


def test_counts_follow_the_spec(built):
    g, _, _ = built
    kinds = {}
    for n in g["nodes"]:
        kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
    trains = 2 * 8 + 2 * 4
    assert kinds["ups"] == trains and kinds["busbar_section"] == trains
    assert kinds["generator"] == trains + 2                      # plus the house generators
    assert kinds["transformer"] == trains + 3
    assert kinds["dry_cooler"] == 2 * 4 + 2 * 2 and kinds["chiller"] == 2 * 2
    assert sum(r["count"] for r in g["racks"]) == 2 * 20 + 2 * 9
    # a big module's racks are split over its two groups of four trains
    assert sorted(r["count"] for r in g["racks"] if r["group"] == "BLD1-M02") == [10, 10]


def test_every_mv_board_has_a_normally_open_alternative(built):
    g, _, _ = built
    nodes = {n["id"]: n for n in g["nodes"]}
    for s in "ABC":
        srcs = nodes[f"MV-SWBD-{s}"]["sources"]
        assert [x["normally_open"] for x in srcs] == [False, True]


def test_plan_children_sit_inside_their_parents(built):
    _, p, _ = built

    def walk(a, w, h):
        for c in a.get("children", []):
            assert c["x"] >= -0.01 and c["y"] >= -0.01, c["id"]
            assert c["x"] + c["w"] <= w + 0.01 and c["y"] + c["h"] <= h + 0.01, c["id"]
            walk(c, c["w"], c["h"])

    for b in p["root"]["children"]:
        walk(b, b["w"], b["h"])


def test_live_runtime_weights_lumped_racks(built):
    from dtpower.live.graph import SiteGraph
    from dtpower.live.runtime import LiveSite

    _, _, f = built
    s = LiveSite(graph=SiteGraph(f))
    assert s.p["mech_pct"] == 8.0                                 # the site's own default
    s.command("start")
    for _ in range(200):
        s.step()
    m = s.summary()
    assert m["job"]["racks"] == 58
    rack_ac = m["it"]["rack_ac_kw"]
    assert rack_ac > 58 * 42.6                                    # more than the idle load of every real rack
    bus = sum(s.el.P[k] for k in s.g.order if s.g.nodes[k]["kind"] == "busbar_section")
    assert bus == pytest.approx(rack_ac + m["it"]["support_kw"], rel=0.02)
    assert abs(m["grid"]["v_11kv_a"] - 33000) / 33000 < 0.06


def test_trip_closes_the_alternative_incomer(built):
    from dtpower.live.graph import SiteGraph
    from dtpower.live.runtime import LiveSite

    _, _, f = built
    s = LiveSite(graph=SiteGraph(f))
    s.trip("TX-HV-A")
    for _ in range(20):
        s.step()
    a = s.assets(["TX-HV-A", "TX-HV-B", "MV-SWBD-A"])
    assert a["TX-HV-A"][0] == 0
    assert a["MV-SWBD-A"][2] > 0.9 * 33000                       # section A still alive, now from B
    assert any("MV board A moved to TX-HV-B" in e["text"] for e in s.summary()["events"])


def test_split_secondaries_share_a_tripped_transformer_between_both_survivors(tmp_path):
    import copy
    import json

    from dtpower.live.graph import SiteGraph
    from dtpower.live.runtime import LiveSite

    spec = copy.deepcopy(SPEC)
    spec["intake"]["split_secondary"] = True
    g, _ = bms.build(spec)
    N = {n["id"]: n for n in g["nodes"]}
    boards = sorted(k for k in N if k.startswith("MV-SWBD-"))
    assert boards == ["MV-SWBD-A1", "MV-SWBD-A2", "MV-SWBD-B1", "MV-SWBD-B2", "MV-SWBD-C1", "MV-SWBD-C2"]
    assert N["TX-HV-A1"]["unit"] == "TX-HV-A" and N["TX-HV-A1"]["rating"]["power_kva"] == 30000
    alt = {b: N[f"CB-MV-ALT-{b[8:]}"]["sources"][0]["id"] for b in boards}
    assert alt["MV-SWBD-A1"] == "TX-HV-B2" and alt["MV-SWBD-A2"] == "TX-HV-C1"   # one board to each survivor
    f = tmp_path / "split.json"
    f.write_text(json.dumps(g))
    s = LiveSite(graph=SiteGraph(f))
    s.trip("TX-HV-A")
    for _ in range(20):
        s.step()
    a = s.assets(["TX-HV-A1", "TX-HV-A2", "MV-SWBD-A1", "MV-SWBD-A2", "TX-HV-B2", "TX-HV-C1"])
    assert a["TX-HV-A1"][0] == 0 and a["TX-HV-A2"][0] == 0
    assert a["MV-SWBD-A1"][2] > 0.9 * 33000 and a["MV-SWBD-A2"][2] > 0.9 * 33000
    assert a["TX-HV-B2"][0] > 0 and a["TX-HV-C1"][0] > 0


def test_year_simulation_takes_the_site_profile(built, tmp_path):
    import os
    import subprocess
    import sys

    g, _, _ = built
    g = {**g, "profile": {**g["profile"], "site_year": {
        "title": "Test campus year", "site": {"blocks": 4, "ai_racks": 58, "gpus": 58 * 72, "ups_units": 24,
                                               "ups_kw": 2250.0, "source": "test"},
        "defaults": {"racks": 58, "support_kw": 440, "ffr_mw": 30},
        "scenarios": [{"id": "extra", "label": "Extra", "description": "", "params": {"racks": 40}}]}}}
    f = tmp_path / "site.json"
    f.write_text(json.dumps(g))
    code = ("import json; from dtpower.sims import site_year as s; d = s.describe(); "
            "print(json.dumps([d['title'], d['site']['ups_units'], "
            "[x['default'] for x in d['schema'] if x['key'] == 'racks'][0], [x['id'] for x in d['scenarios']][-1], "
            "s.CELL_RACKS]))")
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "DTPOWER_SITE": str(f)},
                         cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == ["Test campus year", 24, 58, "extra", 2]
