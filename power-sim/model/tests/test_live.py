"""The live 40 MW site: graph, physics balances, events and the rack drill-down."""

import math

import pytest

from dtpower.live import rack as rackmod
from dtpower.live.graph import SiteGraph
from dtpower.live.runtime import LiveSite

DT = 0.05


@pytest.fixture(scope="module")
def graph():
    return SiteGraph()


@pytest.fixture()
def site():
    return LiveSite()


def run(s, seconds):
    for _ in range(round(seconds / DT)):
        s.step()


def grid_kw(s):
    return s.summary()["grid"]["kw"]


# ── the graph ────────────────────────────────────────────────────────────────

def test_graph_matches_the_model(graph):
    assert len(graph.nodes) == 1193
    assert len(graph.racks) == 192 and len(graph.support) == 172
    assert sum(1 for n in graph.nodes.values() if n["kind"] == "ups") == 56
    assert sorted(graph.roots)[:2] == ["B1-GEN-A", "B1-GEN-B"] or "GRID-A" in graph.roots


def test_every_rack_has_four_busways_one_per_lineup(graph):
    for r in graph.racks:
        assert sorted(f["busway"] for f in r["feeds"]) == ["A", "B", "C", "D"]
        nodes = [f["node"] for f in r["feeds"]]
        assert len(set(nodes)) == 4
        assert all(graph.nodes[n]["kind"] == "busbar_section" for n in nodes)
        assert sum(f["feeds"] for f in r["feeds"]) == r["shelves"] == 8


def test_bus_coupler_is_normally_open_and_everything_else_is_live(graph):
    tie = [s for s in graph.nodes["MV-SWBD-B"]["sources"] if s.get("normally_open")]
    assert tie and tie[0]["standby"]
    live = graph.energized(set())
    dead = [k for k, v in live.items() if not v]
    # only the standby generators and their own breakers are dead
    assert all(graph.nodes[k]["kind"] == "generator" or "GEN" in k for k in dead)
    assert sum(1 for k in dead if graph.nodes[k]["kind"] == "generator") == 24


def test_generators_and_bypasses_are_standby(graph):
    main = graph.nodes["B1-IT-MAIN-SWBD-A"]
    assert [s["id"] for s in graph.active("B1-IT-MAIN-SWBD-A")] == ["B1-CB-TX-A"]
    crit = [s["id"] for s in graph.active("B1-IT-CRITICAL-SWBD-A")]
    assert sorted(crit) == ["B1-CB-UPSOUT-1A", "B1-CB-UPSOUT-2A", "B1-CB-UPSOUT-3A"]
    assert len(main["sources"]) == 2


# ── physics ──────────────────────────────────────────────────────────────────

def test_power_balances_from_grid_to_racks(site):
    site.command("start")
    run(site, 60)
    m = site.summary()
    loads = m["it"]["rack_ac_kw"] + m["it"]["support_kw"] + m["mech_kw"]
    loss = m["losses_kw"]["busways_cables"] + m["losses_kw"]["ups"] + m["losses_kw"]["transformers"]
    # UPS recharge and smoothing also pass through the UPS input; at full charge with smoothing off, none
    assert m["grid"]["kw"] == pytest.approx(loads + loss, rel=0.005)
    assert 27000 < m["grid"]["kw"] < 33000
    # IT DC plus shelf losses, less what the shelf stores give up, is the racks' AC input
    it = m["it"]
    assert it["gpu_dc_kw"] + m["losses_kw"]["shelves"] - it["shelf_store_kw"] == pytest.approx(it["rack_ac_kw"], rel=1e-6)


def test_current_adds_up_at_a_critical_board(site):
    site.command("start")
    run(site, 40)
    a = site.assets()
    board = "B1-IT-CRITICAL-SWBD-A"
    kids = [c for c, _, _ in site.g.children[board]]
    i_kids = sum(a[k][3] for k in kids)
    assert a[board][3] == pytest.approx(i_kids, rel=0.02)


def test_ups_output_holds_voltage_while_the_main_board_sags(site):
    site.command("start")
    run(site, 30)
    site.command("sag", residual_pct=80, duration_ms=500)
    run(site, 0.2)
    a = site.assets(["B1-IT-MAIN-SWBD-A", "B1-IT-CRITICAL-SWBD-A"])
    assert a["B1-IT-MAIN-SWBD-A"][2] < 0.85 * 400
    assert a["B1-IT-CRITICAL-SWBD-A"][2] == pytest.approx(400, abs=4)


def test_tap_changer_brings_the_11kv_bus_back_into_band(site):
    site.command("start")
    run(site, 60)
    v = site.summary()["grid"]["v_11kv_a"]
    assert abs(v - 11000) / 11000 <= 0.011


# ── the job ──────────────────────────────────────────────────────────────────

def test_job_runs_init_train_checkpoint_and_restarts_after_a_failure(site):
    site.configure(ckpt_every_s=30, ckpt_s=5, init_s=5, restart_s=10)
    site.command("start")
    assert site.job.state == "init"
    run(site, 6)
    assert site.job.state == "train"
    run(site, 31)
    assert site.job.state == "ckpt"
    run(site, 6)
    site.command("fail", rack="H2-C05", gpu=17)
    run(site, 0.5)
    racks = {r[0]: r for r in site.racks()}
    assert racks["H2-C05"][5] == "failed"
    assert sum(1 for r in racks.values() if r[5] == "halted") == 191
    d = site.rack("H2-C05")
    assert d["gpus"][17]["state"] == "failed" and d["gpus"][17]["kw"] == 0
    run(site, 10)
    assert site.job.state == "init"


def test_training_swings_and_lock_step_racks_move_together(site):
    site.configure(gpu_smoothing=False, shelf_storage=False, init_s=2)
    site.command("start")
    run(site, 10)
    levels = []
    for _ in range(40):
        site.step()
        levels.append(sum(site.rack_dc))
    assert max(levels) - min(levels) > 0.3 * 192 * 142     # the iteration swing, unsmoothed
    r = site.racks()
    assert len({x[1] for x in r}) == 1                      # desync 0: every rack identical


# ── the rack drill-down ──────────────────────────────────────────────────────

def test_rack_parts_add_up_and_a_gpu_peaks_at_its_board_power(site):
    site.command("start")
    run(site, 30)
    d = site.rack("H1-C18")
    assert sum(d["parts_kw"].values()) == pytest.approx(d["dc_kw"], rel=1e-6)
    assert sum(t["kw"] for t in d["trays"]) + d["parts_kw"]["other"] == pytest.approx(d["dc_kw"], rel=1e-6)
    assert sum(f["kw"] for f in d["feeds"]) == pytest.approx(d["ac_kw"], rel=1e-6)
    assert len(d["gpus"]) == 72 and len(d["feeds"]) == 8 and len(d["shelves"]) == 8
    x, parts = rackmod.split(142.0)
    assert x == pytest.approx(1.0)
    assert parts["gpu"] / 72 == pytest.approx(1.4)
    assert rackmod.IDLE_KW == pytest.approx(42.6)
    for f in d["feeds"]:
        assert f["a"] == pytest.approx(f["kw"] * 1000 / (math.sqrt(3) * f["v"] * 0.99), rel=1e-6)
        assert f["load_pct"] < 60          # N+N: half the shelves could carry the rack


def test_rollups_add_up_to_the_site(site):
    site.command("start")
    run(site, 20)
    total = sum(site.rack_dc)
    for level in ("block", "hall", "row", "group"):
        assert sum(o["dc_kw"] for o in site.rollup(level).values()) == pytest.approx(total, rel=1e-9)
    assert site.rollup("site")["site"]["gpus"] == 13824


# ── grid events ──────────────────────────────────────────────────────────────

def test_frequency_event_moves_load_onto_the_ups_batteries(site):
    site.command("start")
    run(site, 40)
    r = site.command("freq_event", name="event_01_20260531T184556")
    assert r["ok"]
    run(site, 20)                       # the replay starts 20 s before the lowest sample
    m = site.summary()
    assert m["grid"]["freq_hz"] < 49.5
    assert m["grid"]["ffr_kw"] == pytest.approx(20000, rel=0.01)
    # the batteries carry 20 MW of the IT load: grid = loads + losses - frequency response
    loads = m["it"]["rack_ac_kw"] + m["it"]["support_kw"] + m["mech_kw"]
    loss = m["losses_kw"]["busways_cables"] + m["losses_kw"]["ups"] + m["losses_kw"]["transformers"]
    assert m["ups_battery_kw"]["recharge"] == 0
    ffr = m["ups_battery_kw"]["frequency_response"]
    assert ffr > 0.97 * 20000
    assert m["grid"]["kw"] == pytest.approx(loads + loss - ffr, rel=0.001)
    assert any(u.status == "frequency response" for u in site.ups.values())


def test_losing_a_grid_transformer_closes_the_bus_coupler(site):
    site.command("start")
    run(site, 40)
    total = grid_kw(site)
    site.command("trip_tx", tx="TX-HV-B")
    run(site, 2)
    a = site.assets(["TX-HV-A", "TX-HV-B", "MV-SWBD-B"])
    assert a["TX-HV-B"][0] == 0 and a["TX-HV-B"][6] == "out of service"
    assert a["MV-SWBD-B"][2] > 10000
    assert a["TX-HV-A"][0] == pytest.approx(total, rel=0.03)
    site.command("restore_tx")
    run(site, 2)
    assert site.assets(["TX-HV-B"])["TX-HV-B"][0] > 0


def test_rack_detail_losses_stay_positive_while_the_shelf_store_gives(site):
    """AC in may sit below DC out while the capacitor store covers a rising edge;
    the drill-down must report that as store power, not as a negative loss."""
    site.command("start")
    rid = site.g.racks[0]["id"]
    seen_store = False
    for _ in range(round(30 / DT)):
        site.step()
        d = site.rack(rid)
        assert d["loss_kw"] >= 0
        assert d["ac_kw"] == pytest.approx(d["dc_kw"] - d["store_kw"] + d["loss_kw"], abs=1e-6)
        assert all(sh["eff_pct"] <= 100 for sh in d["shelves"])
        seen_store |= d["store_kw"] > 0.05 and d["ac_kw"] < d["dc_kw"]
    assert seen_store, "expected the store to carry part of a rising edge"


def test_scenario_split_gives_every_workload_a_pod_and_uses_every_pod():
    from dtpower.live.scenarios import BUILTIN, expand
    for n in (1, 3, 4, 36):
        blocks = list(range(1, n + 1))
        for name, sc in BUILTIN.items():
            ws = expand(sc, blocks)
            got = [b for w in ws for b in w["blocks"]]
            assert sorted(got) == blocks, (name, n)
            if n >= len(sc["workloads"]):
                assert len(ws) == len(sc["workloads"]), (name, n)


def test_mixed_scenario_runs_training_and_serving_side_by_side():
    s = LiveSite(params={"scenario": "mixed"})
    for _ in range(int(40 / s.p["dt_s"])):
        s.step()
    m = s.summary()
    states = {w["type"]: w["state"] for w in m["workloads"]}
    assert m["scenario"] == "mixed"
    assert states == {"training": "train", "inference": "serving", "idle": "idle"}
    assert {x["id"] for x in m["scenarios"]} >= {"training", "mixed", "inference"}
    assert s.command("scenario", name="inference")["ok"]
    assert {w["type"] for w in s.summary()["workloads"]} == {"inference"}
    assert not s.command("scenario", name="no-such")["ok"]


def test_traffic_follows_the_users_local_day_and_a_second_region_widens_the_peak():
    import datetime as dt
    from zoneinfo import ZoneInfo
    from dtpower.live.traffic import Traffic
    syd = ZoneInfo("Australia/Sydney")
    def day(tr, d=22):
        return [tr.multiplier(dt.datetime(2026, 12, d, h, 30, tzinfo=syd)) for h in range(24)]
    au, mix = day(Traffic("office", "au")), day(Traffic("office", {"au": 0.5, "sea": 0.5}))
    assert max(au) <= 1.0 + 1e-9 and max(mix) <= 1.0 + 1e-9
    assert 12 <= au.index(max(au)) <= 16 and au[3] < 0.2 * max(au)        # afternoon peak, quiet night
    assert mix[19] > au[19] + 0.2                                           # SE Asia keeps the evening busy
    assert max(day(Traffic("office", "au"), 27)) < 0.5                      # Sunday is far quieter
    assert min(day(Traffic("global-chat"))) > 0.4                           # multi-region: flat


def test_a_chat_pool_draws_less_at_night_than_in_the_afternoon():
    def pool_kw(hour):
        s = LiveSite(params={"scenario": "inference", "clock_utc": f"2026-12-22T{hour:02d}:00:00+11:00"})
        for _ in range(int(30 / s.p["dt_s"])):
            s.step()
        w = next(w for w in s.summary()["workloads"] if w["id"] == "vllm-1")
        return w["dc_kw"], w["traffic_pct"]
    (night, tn), (day, td) = pool_kw(3), pool_kw(14)
    assert tn < 25 < 80 < td
    assert night < 0.8 * day


def test_runner_keeps_stepping_after_speed_drops():
    """Lowering the speed must not leave the pacing target behind sim time (the sim used to freeze)."""
    import time
    from dtpower.live.runtime import Runner
    s = LiveSite()
    r = Runner(s).start()
    try:
        time.sleep(1.0)
        s.p["speed"] = 0.5
        t0 = s.t
        time.sleep(1.0)
        assert s.t > t0 + 0.2
    finally:
        r.stop_flag.set()
        r.thread.join(timeout=5)
