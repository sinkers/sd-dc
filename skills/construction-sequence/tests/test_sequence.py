"""The sequence compiler on an invented site: a slab, a plinth on it, a
generator on the plinth, an old container to remove, a trench line and a crane."""

import datetime as dt
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import sequence as sq  # noqa: E402

PARTS = [
    {"name": "Slab", "label": "Slab", "path": ["Site"], "bbox": [0, 0, -150, 20000, 10000, 0]},
    {"name": "Plinth", "label": "PLINTH GEN 1", "path": ["Plinths"],
     "bbox": [1000, 1000, 0, 5000, 3000, 750]},
    {"name": "Gen", "label": "Generator 1", "path": ["Plant", "GEN 1 UNIT"],
     "bbox": [1200, 1200, 750, 4800, 2800, 3500]},
    {"name": "Box", "label": "Old container", "path": ["Existing", "To remove"],
     "bbox": [10000, 1000, 0, 16000, 3500, 2600]},
    {"name": "Hall", "label": "Hall wall", "path": ["Building"],
     "bbox": [0, 6000, 0, 20000, 6200, 4000]},
]
OVERLAYS = [
    {"name": "Trench", "label": "Trench LV", "path": ["Works", "W02"], "lines": [[[0, 0, 0], [1, 1, 0]]]},
    {"name": "Crane", "label": "CS1 outriggers", "path": ["Works", "W04"], "lines": [[[0, 0, 0], [1, 1, 0]]]},
    {"name": "Fence", "label": "Boundary", "path": ["Site"], "lines": [[[0, 0, 0], [1, 1, 0]]]},
]


def plan(**over):
    p = {
        "site": "Demo", "start": "2027-01-04",            # a Monday
        "calendar": {"holidays": ["2027-01-26"]},
        "existing": {"all": [{"path": "Existing"}],
                     "refit": [{"path": "Site"}, {"path": "Building"}]},
        "context": [{"label": "^Boundary$"}],
        "layers": [
            {"id": "L1", "name": "Enabling", "tasks": [
                {"id": "E1", "name": "Remove container", "days": 3, "source": "test",
                 "removes": [{"label": "^Old container$"}]},
            ]},
            {"id": "L2", "name": "Civil", "tasks": [
                {"id": "C0", "name": "Slab", "days": 5, "source": "test",
                 "builds": [{"path": "Site"}], "modes": ["ground_up"]},
                {"id": "C1", "name": "Trench", "days": 4, "after": ["E1"], "source": "test",
                 "temp": [{"label": "^Trench"}]},
                {"id": "C2", "name": "Plinth", "days": 5, "after": ["C1:SS+2"], "source": "test",
                 "builds": [{"path": "Plinths"}]},
            ]},
            {"id": "L3", "name": "Plant", "tasks": [
                {"id": "P1", "name": "Lift generator", "days": 1, "after": ["C2+7"],
                 "source": "test", "lift": True, "builds": [{"path": "GEN 1 UNIT"}],
                 "temp": [{"path": "W04"}]},
                {"id": "M", "name": "Energised", "days": 0, "after": ["P1"], "source": "test"},
            ]},
        ],
        "service_access": [{"name": "gen service", "targets": [{"label": "^Generator"}],
                            "clearance_m": 1.0}],
    }
    p.update(over)
    return p


def compiled(mode="refit", **over):
    return sq.compile_plan(plan(**over), PARTS, OVERLAYS, mode)


def by_id(result):
    return {t["id"]: t for t in result["tasks"]}


def test_rules_match_path_label_and_name():
    r = sq.compile_rules([{"path": "Plinths"}, {"label": "^Gen", "path": "Plant"}])
    assert sq.matches(PARTS[1], r) and sq.matches(PARTS[2], r)
    assert not sq.matches(PARTS[0], r)
    assert sq.matches(PARTS[2], sq.compile_rules([{"path": "^GEN \\d"}]))
    assert sq.matches(PARTS[2], sq.compile_rules("GEN 1 UNIT"))
    assert sq.matches(PARTS[2], sq.compile_rules([{"path": ["Plant", "^GEN"]}]))
    assert not sq.matches(PARTS[2], sq.compile_rules([{"path": ["Plinths", "^GEN"]}]))


def test_calendar_skips_weekends_and_holidays():
    cal = sq.Calendar("2027-01-22", holidays=["2027-01-26"])   # a Friday
    assert [cal.date(i) for i in range(3)] == [
        dt.date(2027, 1, 22), dt.date(2027, 1, 25), dt.date(2027, 1, 27)]


def test_schedule_finish_to_start_lags_and_start_to_start():
    t = by_id(compiled())
    assert t["E1"]["start"] == "2027-01-04" and t["E1"]["finish"] == "2027-01-06"
    assert t["C1"]["start"] == "2027-01-07"                  # FS after E1
    assert t["C2"]["start"] == "2027-01-11"                  # SS+2 on C1
    # C2 ends Fri 15 Jan; seven clear working days (18-22, 25, 27: the 26th is
    # a holiday) put the lift on Thu 28 Jan, and the milestone on its finish.
    assert t["P1"]["start"] == "2027-01-28"
    assert t["M"]["start"] == t["M"]["finish"] == "2027-01-28"
    assert t["P1"]["critical"] and t["M"]["critical"]


def test_refit_keeps_existing_and_drops_ground_up_tasks():
    r = compiled("refit")
    assert "C0" not in by_id(r)
    assert r["parts"]["Slab"]["build"] == "existing"
    assert r["parts"]["Box"] == {"build": "existing", "remove": "E1"}
    g = compiled("ground_up")
    assert g["parts"]["Slab"]["build"] == "C0"
    assert g["parts"]["Box"] == {"build": "existing", "remove": "E1"}   # "all"
    assert any("no task builds Hall wall" in c["text"] for c in g["checks"])


def test_overlays_follow_their_tasks_and_context_is_always_shown():
    r = compiled()
    assert r["overlays"]["Trench"] == {"temp": ["C1"]}
    assert r["overlays"]["Crane"] == {"temp": ["P1"]}
    assert r["overlays"]["Fence"] == {"always": True}


def test_support_check_catches_a_lift_before_its_plinth():
    p = plan()
    p["layers"][2]["tasks"][0]["after"] = ["C1"]            # lift no longer waits
    r = sq.compile_plan(p, PARTS, OVERLAYS, "refit")
    errs = [c for c in r["checks"] if c["check"] == "support"]
    assert errs and "Generator 1" in errs[0]["text"] and "PLINTH" in errs[0]["text"]
    assert not [c for c in compiled()["checks"] if c["check"] == "support"]


def test_unassigned_part_and_empty_rule_are_reported():
    p = plan(existing={"all": [{"path": "Existing"}, {"path": "Building"}]})
    p["layers"][1]["tasks"][2]["builds"] = [{"path": "Nowhere"}]
    r = sq.compile_plan(p, PARTS, OVERLAYS, "refit")
    texts = " ".join(c["text"] for c in r["checks"])
    assert "no task builds Slab" in texts and "no task builds PLINTH GEN 1" in texts
    assert "C2 Plinth: its rules match nothing" in texts


def test_access_zone_reports_an_obstruction_but_not_the_plinth():
    parts = PARTS + [{"name": "Pole", "label": "Pole", "path": ["Site"],
                      "bbox": [5300, 1500, 0, 5500, 1700, 9000]}]
    r = sq.compile_plan(plan(), parts, OVERLAYS, "refit")
    hits = [c["text"] for c in r["checks"] if c["check"] == "access"]
    assert hits == ["gen service round Generator 1: Pole in the clearance zone"]
    assert r["access_zones"][0]["box"][:2] == [200, 200]


def test_access_ignores_connections_removed_items_and_ignore_rules():
    parts = PARTS + [
        {"name": "Pipe", "label": "Pipe to gen", "path": ["Pipes"],      # touches the gen
         "bbox": [4800, 2000, 1500, 6000, 2100, 1600]},
        {"name": "Old", "label": "Old container", "path": ["Existing", "To remove"],
         "bbox": [300, 1200, 0, 900, 1800, 2000]},
        {"name": "Sign", "label": "Sign", "path": ["Site"],
         "bbox": [1500, 300, 0, 1600, 400, 2000]},
    ]
    p = plan()
    p["service_access"][0]["ignore"] = [{"label": "^Sign$"}]
    r = sq.compile_plan(p, parts, OVERLAYS, "refit")
    assert not [c for c in r["checks"] if c["check"] == "access"]


def test_a_task_without_a_duration_or_source_is_refused():
    p = plan()
    del p["layers"][0]["tasks"][0]["days"]
    with pytest.raises(sq.PlanError, match="no duration"):
        sq.compile_plan(p, PARTS, OVERLAYS, "refit")
    p = plan()
    del p["layers"][0]["tasks"][0]["source"]
    with pytest.raises(sq.PlanError, match="no source"):
        sq.compile_plan(p, PARTS, OVERLAYS, "refit")


def test_cycles_and_unknown_predecessors_are_refused():
    p = plan()
    p["layers"][0]["tasks"][0]["after"] = ["M"]
    with pytest.raises(sq.PlanError, match="cycle"):
        sq.compile_plan(p, PARTS, OVERLAYS, "refit")
    p = plan()
    p["layers"][0]["tasks"][0]["after"] = ["C0"]             # ground_up only
    with pytest.raises(sq.PlanError, match="not in the plan"):
        sq.compile_plan(p, PARTS, OVERLAYS, "refit")
    p["layers"][0]["tasks"][0]["after"] = ["C0?"]            # optional: dropped
    assert by_id(sq.compile_plan(p, PARTS, OVERLAYS, "refit"))["E1"]["start"] == "2027-01-04"
    p["layers"][0]["tasks"][0]["after"] = ["NOPE?"]          # in no mode: a typo
    with pytest.raises(sq.PlanError, match="NOPE"):
        sq.compile_plan(p, PARTS, OVERLAYS, "refit")


def test_report_lists_tasks_and_checks():
    md = sq.report(compiled())
    assert "| Plant | P1 Lift generator **critical** |" in md and "## Checks" in md


def crane_plan(at, **logistics):
    """The demo plan with the generator lifted by a crane set up at `at`, a
    lane at y=-3 m, a fence along y=-5 m with a gate at x 18-22 m."""
    p = plan()
    p["layers"][2]["tasks"][0]["crane"] = {"setup": "CS1", "at": at}
    p["logistics"] = {"crane": {"carrier_m": [10, 2.5], "outriggers_m": [6, 5],
                                "lane_y": -3000, "truck_offset_m": 12,
                                "route_in": [[20000, -20000], [20000, -3000]]},
                      "barriers": [{"label": "^Fence"}], "gates": [{"label": "^Gate"}]}
    p["logistics"]["crane"].update(logistics)
    return p


FENCE = [{"name": "F", "label": "Fence", "path": ["Site"], "bbox": [-30000, -5000, 0, 60000, -5000, 0],
          "lines": [[[-30000, -5000, 0], [60000, -5000, 0]]]},
         {"name": "G", "label": "Gate", "path": ["Site"], "bbox": [18000, -5000, 0, 22000, -5000, 0],
          "lines": [[[18000, -5000, 0], [22000, -5000, 0]]]}]


def crane_checks(p, parts=PARTS, overlays=None):
    r = sq.compile_plan(p, parts, (overlays or OVERLAYS) + FENCE, "refit")
    return r, {c["check"]: c["text"] for c in r["checks"] if c["check"].startswith(("crane", "truck"))}



def test_a_clear_crane_plan_passes_and_gives_the_viewer_its_setup():
    r, found = crane_checks(crane_plan([3000, -2000]))
    assert found == {}
    p1 = {t["id"]: t for t in r["tasks"]}["P1"]
    assert p1["setup"]["at"] == [3000, -2000] and "Gen" in p1["setup"]["loads"]


def test_the_crane_body_over_a_plinth_is_an_error():
    _, found = crane_checks(crane_plan([3000, 2000]))
    assert "stands over PLINTH GEN 1" in found["crane-carrier"]


def test_outrigger_pads_on_a_plinth_or_across_a_fence_are_errors():
    _, found = crane_checks(crane_plan([2000, -1000], outriggers_m=[6, 6]))
    assert "pads land on PLINTH GEN 1" in found["crane-setup"]
    _, found = crane_checks(crane_plan([3000, -2000], outriggers_m=[6, 7]))
    assert "crosses Fence" in found["crane-setup"]


def test_the_route_may_cross_a_fence_only_at_a_gate():
    _, found = crane_checks(crane_plan([3000, -2000]))
    assert "crane-route" not in found
    _, found = crane_checks(crane_plan([3000, -2000],
                                       route_in=[[40000, -20000], [40000, -3000]]))
    assert "passes through Fence" in found["crane-route"]


def test_a_fence_section_taken_down_lets_the_crane_through_while_it_is_down():
    route = [[40000, -20000], [40000, -3000]]
    p = crane_plan([3000, -2000], route_in=route)
    p["logistics"]["openings"] = [{"name": "S", "box": [38000, -6000, 42000, -4000],
                                   "open": "E1", "close": "P1"}]
    _, found = crane_checks(p)
    assert "crane-route" not in found
    p["logistics"]["openings"][0].update(open="M", close="M")   # down only after
    _, found = crane_checks(p)
    assert "passes through Fence" in found["crane-route"]
    p["logistics"]["openings"][0]["open"] = "NOPE"
    _, found = crane_checks(p)
    assert "not in the plan" in found["crane-plan"]


def test_no_go_zones_and_overhead_line_clearance():
    line = {"name": "OH", "label": "HV line", "path": ["Site"], "bbox": [-30000, -9000, 0, 60000, -9000, 0],
            "lines": [[[-30000, -9000, 0], [60000, -9000, 0]]]}
    ring = {"name": "NG", "label": "Pole no-go", "path": ["Site"], "bbox": [4000, -6000, 0, 6000, -4000, 0],
            "lines": [[[4000, -6000, 0], [6000, -6000, 0], [6000, -4000, 0], [4000, -4000, 0], [4000, -6000, 0]]]}
    p = crane_plan([3000, -2000])
    p["logistics"]["no_go"] = [{"name": "HV", "rules": [{"label": "^HV line$"}]}]
    _, found = crane_checks(p, overlays=OVERLAYS + [line])
    assert "comes within 4.0 m of HV line" in found["crane-nogo"]       # warn: no clearance
    p["logistics"]["no_go"][0]["clearance_m"] = 6
    _, found = crane_checks(p, overlays=OVERLAYS + [line])
    assert "inside the 6 m clearance" in found["crane-nogo"]
    p["logistics"]["no_go"] = [{"name": "poles", "rules": [{"label": "no-go"}]}]
    _, found = crane_checks(p, overlays=OVERLAYS + [ring])
    assert "enters poles" in found["crane-nogo"]


def test_an_isolated_line_lets_lifts_inside_the_window_go_ahead():
    ring = {"name": "NG", "label": "Pole no-go", "path": ["Site"], "bbox": [4000, -6000, 0, 6000, -4000, 0],
            "lines": [[[4000, -6000, 0], [6000, -6000, 0], [6000, -4000, 0], [4000, -4000, 0], [4000, -6000, 0]]]}
    p = crane_plan([3000, -2000])
    p["logistics"]["no_go"] = [{"name": "poles", "rules": [{"label": "no-go"}],
                                "isolated": {"from": "P1", "to": "P1", "permit": "E1"}}]
    r, found = crane_checks(p, overlays=OVERLAYS + [ring])
    assert "lifts under the isolation of poles" in found["crane-nogo"]
    assert not [c for c in r["checks"] if c["level"] == "error"]
    p["logistics"]["no_go"][0]["isolated"]["permit"] = "M"          # agreed too late
    r, _ = crane_checks(p, overlays=OVERLAYS + [ring])
    assert any("after the isolation starts" in c["text"] for c in r["checks"])


def test_something_tall_inside_the_outrigger_spread_is_an_error():
    parts = PARTS + [{"name": "Post", "label": "Light post", "path": ["Site"],
                      "bbox": [5000, -4300, 0, 5200, -4100, 6000]}]
    _, found = crane_checks(crane_plan([3000, -2000]), parts)
    assert "Light post stands inside the outrigger spread" in found["crane-setup"]


def test_a_blocked_truck_spot_is_an_error():
    parts = PARTS + [{"name": "Kiosk", "label": "Kiosk", "path": ["Site"],
                      "bbox": [13000, -4000, 0, 16000, -2000, 2500]}]
    _, found = crane_checks(crane_plan([3000, -2000]), parts)
    assert "blocked by Kiosk" in found["truck-park"]


def test_a_crane_lift_without_a_setup_is_an_error():
    p = crane_plan(None)
    del p["layers"][2]["tasks"][0]["crane"]["at"]
    _, found = crane_checks(p)
    assert "has no set-up" in found["crane-plan"]


def test_a_crane_mobilised_long_before_its_lift_is_flagged():
    p = plan()
    p["layers"][1]["tasks"].append({"id": "K0", "name": "Mobilise crane", "days": 1,
                                    "after": ["E1"], "source": "test",
                                    "crane": {"role": "mobilise"}})
    p["layers"][2]["tasks"][0]["crane"] = {"setup": "CS1"}
    idle = [c["text"] for c in sq.compile_plan(p, PARTS, OVERLAYS, "refit")["checks"]
            if c["check"] == "crane-idle"]
    assert len(idle) == 1 and "before its first lift (P1" in idle[0]
    p["layers"][1]["tasks"][-1]["after"] = ["C2+6"]           # just in time
    assert not [c for c in sq.compile_plan(p, PARTS, OVERLAYS, "refit")["checks"]
                if c["check"] == "crane-idle"]


def test_a_crane_standing_between_lifts_is_flagged():
    p = plan()
    p["layers"][0]["tasks"][0]["crane"] = {"setup": "CS1"}      # an early removal lift
    p["layers"][2]["tasks"][0]["crane"] = {"setup": "CS1"}
    idle = [c["text"] for c in sq.compile_plan(p, PARTS, OVERLAYS, "refit")["checks"]
            if c["check"] == "crane-idle"]
    assert len(idle) == 1 and "between E1 and P1" in idle[0]


def test_the_template_compiles():
    import yaml
    here = os.path.join(os.path.dirname(__file__), "..", "templates",
                        "sequence.template.yaml")
    with open(here) as fh:
        p = yaml.safe_load(fh)
    r = sq.compile_plan(p, PARTS, OVERLAYS, "ground_up")
    assert [t["id"] for t in r["tasks"]][0] == "E1" and r["working_days"] > 0
