"""Indoor deliveries on an invented hall: a south wall at y=0 with a door
at x 4-7 m, a hall 20 m long and 8 m deep, two racks in a row and a fan wall."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import sequence as sq  # noqa: E402

PARTS = [
    {"name": "Wall", "label": "South wall", "path": ["Hall"], "bbox": [0, -75, 0, 20000, 75, 4000]},
    {"name": "Door", "label": "Load door", "path": ["Hall"], "bbox": [4000, -100, 0, 7000, 100, 3000]},
    {"name": "R1", "label": "Rack 1", "path": ["Pod", "_42_IT_Racks"], "bbox": [12000, 2000, 0, 12800, 3400, 2000]},
    {"name": "R2", "label": "Rack 2", "path": ["Pod", "_42_IT_Racks"], "bbox": [12810, 2000, 0, 13610, 3400, 2000]},
    {"name": "FW", "label": "Fan wall", "path": ["Fans"], "bbox": [2000, 2000, 0, 3600, 5600, 2500]},
    {"name": "Col", "label": "Column", "path": ["Pod", "_45_Columns"], "bbox": [14000, 1800, 0, 14200, 2000, 2400]},
]


def plan(**delivery):
    spec = {"door": "D1", "unit": "item"}
    spec.update(delivery)
    return {
        "site": "Hall", "start": "2027-01-04",
        "existing": {"all": [{"path": "Hall"}]},
        "layers": [{"id": "L", "name": "Fit-out", "tasks": [
            {"id": "F", "name": "Fan wall", "days": 1, "source": "test",
             "builds": [{"path": "Fans"}], "delivery": {"door": "D1"}},
            {"id": "C", "name": "Columns", "days": 1, "after": ["F"], "source": "test",
             "builds": [{"path": "_45_Columns"}], "delivery": {"door": "D1"}},
            {"id": "R", "name": "Racks", "days": 2, "after": ["C"], "source": "test",
             "builds": [{"path": "_42_IT_Racks"}], "delivery": spec},
        ]}],
        "logistics": {"forklift": {"size_m": [2.9, 1.2], "lift_m": 0.15},
                      "doors": {"D1": {"door": [{"label": "^Load door$"}],
                                       "truck_at": [5500, -9000],
                                       "outside": [[5500, -9000], [5500, -1000]],
                                       "inside": [5500, 1000]}}},
    }


def run(p, parts=PARTS):
    r = sq.compile_plan(p, parts, [], "refit")
    return r, [c for c in r["checks"] if c["check"].startswith("delivery")]


def test_a_clear_delivery_passes_and_carries_far_racks_first():
    r, found = run(plan())
    assert found == []
    loads = {t["id"]: t for t in r["tasks"]}["R"]["delivery"]["loads"]
    assert [ld["names"] for ld in loads] == [["R2"], ["R1"]]
    assert loads[0]["path"][-1] == [13210, 2700]


def test_a_load_too_big_for_the_door_is_an_error():
    parts = [dict(p) for p in PARTS]
    parts[1] = dict(parts[1], bbox=[4000, -100, 0, 5200, 100, 2400])      # 1.2 x 2.4 m
    _, found = run(plan(), parts)
    assert any(c["check"] == "delivery-door" and "Fan wall" in c["text"] for c in found)


def test_listed_order_drives_the_near_rack_through_the_far_slot_and_is_caught():
    parts = PARTS + [{"name": "R3", "label": "Rack 3", "path": ["Pod", "_42_IT_Racks"],
                      "bbox": [10000, 2000, 0, 10800, 3400, 2000]}]
    _, found = run(plan(order="listed"), parts)              # R1, R2, then R3 behind them
    assert not any("Rack 3" in c["text"] for c in found)   # R3 is nearer: no problem
    parts = [dict(p) for p in PARTS]
    _, found = run(plan(order="listed"))
    assert any(c["check"] == "delivery-route" and "Rack 1" in c["text"] for c in found)


def test_a_door_not_yet_built_and_a_blocked_truck_are_errors():
    p = plan()
    p["existing"] = {"all": [{"label": "^South wall$"}]}
    p["layers"][0]["tasks"].append({"id": "D", "name": "Form door", "days": 1, "after": ["R"],
                                    "source": "test", "builds": [{"label": "^Load door$"}]})
    _, found = run(p)
    assert any(c["check"] == "delivery-plan" and "before the door is built" in c["text"]
               for c in found)
    parts = PARTS + [{"name": "Bin", "label": "Skip bin", "path": ["Hall"],
                      "bbox": [5000, -9500, 0, 7000, -8500, 1500]}]
    _, found = run(plan(), parts)
    assert any(c["check"] == "delivery-truck" and "Skip bin" in c["text"] for c in found)


def test_pallets_bring_a_crate_per_group():
    p = plan()
    p["layers"][0]["tasks"][2]["builds"] = [{"path": "Pod"}]
    p["layers"][0]["tasks"][2]["delivery"] = {"door": "D1", "unit": "pallet",
                                              "groups": ["^_45_", "^_42_"]}
    del p["layers"][0]["tasks"][1]
    p["layers"][0]["tasks"][1]["after"] = ["F"]
    r, found = run(p)
    loads = {t["id"]: t for t in r["tasks"]}["R"]["delivery"]["loads"]
    assert [ld["group"] for ld in loads] == ["^_45_", "^_42_"] and all(ld["crate"] for ld in loads)


def test_an_exploded_table_replaces_its_link(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"part_table": [
        {"name": "Link", "label": "Pod", "path": [], "bbox": [0, 0, 0, 1, 1, 1]},
        {"name": "Other", "label": "Other", "path": [], "bbox": [0, 0, 0, 1, 1, 1]}]}))
    (tmp_path / "b.json").write_text(json.dumps({"replaces": ["Link"], "part_table": [
        {"name": "Link:r1", "label": "Rack", "path": [], "bbox": [0, 0, 0, 1, 1, 1]}]}))
    parts = sq.load_parts(str(tmp_path), {"parts": ["a.json", "b.json"]})
    assert sorted(p["name"] for p in parts) == ["Link:r1", "Other"]


def test_aisles_route_round_the_row_and_a_column_in_the_slot_is_a_model_clash():
    # rolled in from an aisle at y 1000; a column the model puts inside Rack 2's
    # footprint is reported as a clash, not as a route the forklift cannot take
    parts = PARTS + [{"name": "Post", "label": "Post", "path": ["Hall"],
                      "bbox": [13500, 2000, 0, 13700, 2200, 2400]}]
    r, found = run(plan(aisles=[{"y": 1000}]), parts)
    assert [c["check"] for c in found] == ["delivery-clash"]
    assert "Rack 2" in found[0]["text"] and "Post" in found[0]["text"]
    loads = {t["id"]: t for t in r["tasks"]}["R"]["delivery"]["loads"]
    assert loads[0]["path"][-3:] == [[5500, 1000], [13210, 1000], [13210, 2700]]


def test_a_handoff_takes_a_load_through_a_gap_narrower_than_the_forklift():
    # an inner wall at x 9.0-9.1 m with a 1.0 m gap at y 2.2-3.2 m; the racks
    # are 1.4 m deep and go through 0.8 m side first
    wall = [{"name": "W1", "label": "Inner wall", "path": ["Hall"], "bbox": [9000, 0, 0, 9100, 2200, 3000]},
            {"name": "W2", "label": "Inner wall 2", "path": ["Hall"], "bbox": [9000, 3200, 0, 9100, 8000, 3000]}]
    parts = PARTS + wall
    racks = lambda found: [c for c in found if c["text"].startswith("R:")]   # noqa: E731
    _, found = run(plan(aisles=[{"y": 2700}]), parts)
    assert any(c["check"] == "delivery-route" and "Inner wall" in c["text"] for c in racks(found))
    r, found = run(plan(aisles=[{"y": 2700, "handoff_x": 8000}]), parts)
    assert racks(found) == []
    ld = {t["id"]: t for t in r["tasks"]}["R"]["delivery"]["loads"][0]
    assert ld["path"][ld["handoff"]] == [8000, 2700]


def test_a_dry_days_only_task_is_marked_and_warned_until_it_has_a_wet_day_allowance():
    p = plan()
    rack = p["layers"][0]["tasks"][2]
    rack["weather"] = "dry"
    r = sq.compile_plan(p, PARTS, [], "refit")
    t = {t["id"]: t for t in r["tasks"]}["R"]
    assert t["weather"] == "dry" and t["wet_days"] == 0
    assert [c["check"] for c in r["checks"] if c["check"] == "weather"] == ["weather"]
    assert "dry days only" in sq.report(r)
    rack["wet_days"] = 1
    r = sq.compile_plan(p, PARTS, [], "refit")
    assert not [c for c in r["checks"] if c["check"] == "weather"]


def _yard(p):
    """A fence along y -20 m with a gate at x 4-12 m, and the road beyond."""
    p["logistics"]["barriers"] = [{"label": "^Fence$"}]
    p["logistics"]["gates"] = [{"label": "^Gate$"}]
    d = p["logistics"]["doors"]["D1"]
    d.update({"truck_at": [8000, -21000], "truck_facing": "south",
              "truck_in": [[30000, -32000], [8000, -32000], [8000, -21000]],
              "outside": [[6000, -17000], [5500, -17000], [5500, -1000]]})
    return [{"name": "fence", "label": "Fence", "path": ["Site"],
             "lines": [[[-20000, -20000, 0], [40000, -20000, 0]]], "bbox": [-20000, -20000, 0, 40000, -20000, 0]},
            {"name": "gate", "label": "Gate", "path": ["Site"],
             "lines": [[[4000, -20100, 0], [12000, -19900, 0]]], "bbox": [4000, -20100, 0, 12000, -19900, 0]},
            {"name": "HS:footprint", "solid": "HS", "footprint": True, "label": "Slab", "path": ["Yard"],
             "lines": [[[3000, -20000, 0], [9000, -20000, 0], [9000, -16000, 0], [7000, -16000, 0],
                        [7000, -100, 0], [4000, -100, 0], [4000, -20000, 0], [3000, -20000, 0]]],
             "bbox": [3000, -20000, 0, 9000, -100, 0]}]


def test_a_truck_backs_in_through_the_gate_and_the_forklift_stays_on_the_slab():
    p = plan()
    overlays = _yard(p)
    p["logistics"]["hardstand"] = [{"path": "Yard"}]
    r = sq.compile_plan(p, PARTS, overlays, "refit")
    assert [c for c in r["checks"] if c["check"].startswith("delivery-")] == []
    dl = {t["id"]: t for t in r["tasks"]}["R"]["delivery"]
    assert dl["truck_facing"] == "south" and dl["truck_in"][-1] == [8000, -21000]
    # no gate: the truck cannot get in
    p["logistics"]["gates"] = []
    r = sq.compile_plan(p, PARTS, overlays, "refit")
    assert any(c["check"] == "delivery-truck" and "Fence" in c["text"] for c in r["checks"])
    # a forklift line off the slab
    p = plan()
    overlays = _yard(p)
    p["logistics"]["hardstand"] = [{"path": "Yard"}]
    p["logistics"]["doors"]["D1"]["outside"] = [[6000, -17000], [8000, -17000], [8000, -1000]]
    r = sq.compile_plan(p, PARTS, overlays, "refit")
    assert any(c["check"] == "delivery-surface" for c in r["checks"])


def test_a_part_is_carried_by_a_slab_only_where_its_outline_runs():
    slab = {"name": "HS", "label": "Slab", "path": ["Yard"], "bbox": [0, 0, -200, 20000, 20000, 0]}
    on = {"name": "A", "label": "On", "path": ["P"], "bbox": [1000, 1000, 0, 2000, 2000, 500]}
    off = {"name": "B", "label": "Off", "path": ["P"], "bbox": [15000, 15000, 0, 16000, 16000, 500]}
    outline = {"HS": [[(0, 0), (4000, 0), (4000, 4000), (0, 4000)]]}     # an L-shaped site's corner
    under = sq.supports([slab, on, off], footprints=outline)
    assert under == {"A": ["HS"]}
    assert set(sq.supports([slab, on, off])) == {"A", "B"}             # by boxes, both


def test_service_clearances_cite_their_requirements():
    p = plan()
    p["service_access"] = [
        {"name": "Rack service", "targets": [{"path": "_42_IT_Racks"}], "clearance_m": 0.6,
         "basis": ["R-1", "R-2"]},
        {"name": "Fan service", "targets": [{"label": "^Fan wall$"}], "clearance_m": 0.5},
    ]
    p["requirements"] = {"source": {"doc": "Spacing register", "rev": "A"},
                         "rows": {"R-1": {"text": "Rack front", "value": "1,000 mm",
                                          "treatment": "MUST", "min_m": 1.0},
                                  "R-3": {"text": "Unused", "value": "-", "treatment": "INFO"}}}
    r = sq.compile_plan(p, PARTS, [], "refit")
    found = [(c["level"], c["text"]) for c in r["checks"] if c["check"] == "requirement"]
    assert ("error", "Rack service cites R-2, which requirements.rows does not hold") in found
    assert any(l == "warn" and "less than R-1" in t for l, t in found)
    assert any(l == "warn" and t.startswith("Fan service") for l, t in found)
    assert r["service_rules"][0]["basis"] == ["R-1", "R-2"]
    assert set(r["requirements"]["rows"]) == {"R-1"}          # only what a rule cites
    zone = next(z for z in r["access_zones"] if z["part"] == "R1")
    assert r["service_rules"][zone["rule"]]["name"] == "Rack service"


def test_a_gate_drawn_as_a_solid_is_an_opening_and_off_slab_can_be_accepted():
    p = plan()
    overlays = [o for o in _yard(p) if o["label"] != "Gate"]
    gate = {"name": "G", "label": "Gate", "path": ["Site"], "bbox": [4000, -20100, 0, 12000, -19900, 2100]}
    p["existing"]["all"].append({"label": "^Gate$"})
    p["logistics"]["hardstand"] = [{"path": "Yard"}]
    d = p["logistics"]["doors"]["D1"]
    d["outside"] = [[8000, -21500], [5500, -21500], [5500, -1000]]     # starts off the slab
    r = sq.compile_plan(p, PARTS + [gate], overlays, "refit")
    found = [c for c in r["checks"] if c["check"].startswith("delivery-")]
    assert not any("Gate" in c["text"] or "Fence" in c["text"] for c in found)
    assert any(c["check"] == "delivery-surface" and c["level"] == "error" for c in found)
    d["off_hardstand"] = "the verge is sealed"
    d["note"] = "Truck at the gate"
    r = sq.compile_plan(p, PARTS + [gate], overlays, "refit")
    found = [c for c in r["checks"] if c["check"] == "delivery-surface"]
    assert found and all(c["level"] == "warn" and "the verge is sealed" in c["text"] for c in found)
    assert {t["id"]: t for t in r["tasks"]}["R"]["delivery"]["note"] == "Truck at the gate"


def test_a_gravity_drain_is_laid_from_its_outfall_upstream():
    named = {
        "P1": {"label": "Pit 1", "bbox": [0, 0, -2000, 900, 900, 0]},
        "P2": {"label": "Pit 2", "bbox": [20000, 0, -2000, 20900, 900, 0]},
        "UP": {"label": "Pipe up", "bbox": [900, 300, -1400, 20000, 600, -1000]},       # shallow
        "OUT": {"label": "Pipe out", "bbox": [20900, 300, -1900, 30000, 600, -1500]},  # deepest
    }
    assert sq.lay_order(list(named), named, "downstream_first") == ["P2", "OUT", "P1", "UP"]
    assert sq.lay_order(list(named), named, "name") == ["OUT", "UP", "P1", "P2"]   # by label
