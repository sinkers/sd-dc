import pytest

from dtpower.components import PowerShelf, TrainingJob, UPS
from dtpower.ripple import metrics, spectrum
from dtpower.sims import SIMS, training_grid as tg

DT_H = 0.02 / 3600       # 20 ms


def run_job(params, seconds, dt_h=DT_H):
    j = TrainingJob(params)
    n = round(seconds / (dt_h * 3600))
    return j, [j.step(i * dt_h, dt_h) for i in range(n)]


# ── training job ──────────────────────────────────────────────────────────────

def test_iteration_energy_is_exact_whatever_the_step():
    """A 2 s iteration integrates to the same mean power at 20 ms and at 700 ms steps."""
    p = {"racks": 1, "start_s": 0, "init_s": 0}
    _, fine = run_job(p, 20)
    _, coarse = run_job(p, 20, dt_h=0.8 / 3600)       # 25 steps that straddle phase edges
    j = TrainingJob(p)
    expect = j.iter_energy / j.p["iteration_s"] * j.spec["max_kw"]
    assert sum(fine) / len(fine) == pytest.approx(expect, rel=1e-6)
    assert sum(coarse) / len(coarse) == pytest.approx(expect, rel=1e-6)


def test_lock_step_swing_matches_phase_levels():
    j, kw = run_job({"racks": 4, "start_s": 0, "init_s": 0}, 10)
    mx = j.spec["max_kw"] * 4
    assert max(kw) == pytest.approx(0.93 * mx, rel=1e-6)
    assert min(kw) == pytest.approx(0.45 * mx, rel=1e-6)


def test_desync_shrinks_the_swing():
    _, lock = run_job({"racks": 8, "start_s": 0, "init_s": 0}, 10)
    _, spread = run_job({"racks": 8, "start_s": 0, "init_s": 0, "desync_ms": 600}, 10)
    assert max(spread) - min(spread[50:]) < 0.8 * (max(lock) - min(lock[50:]))


def test_timeline_checkpoint_failure_restart_end():
    j = TrainingJob({"start_s": 10, "init_s": 5, "ckpt_every_s": 30, "ckpt_s": 10, "fail_at_s": 70,
                     "restart_s": 20, "end_s": 150})
    states = [(round(a), round(b), s) for a, b, s in j.timeline if a < 160]
    assert states[:6] == [(0, 10, "idle"), (10, 15, "init"), (15, 45, "train"), (45, 55, "ckpt"),
                          (55, 70, "train"), (70, 90, "idle")]
    assert states[6] == (90, 95, "init")
    assert states[-1][2] == "idle" and states[-1][0] == 150


def test_floor_burns_and_ramp_down_limit_holds():
    p = {"racks": 1, "start_s": 0, "init_s": 0, "fail_at_s": 10, "restart_s": 30,
         "floor_enabled": True, "floor_pct": 65, "ramp_down_enabled": True, "ramp_down_pct_s": 20}
    j, kw = run_job(p, 20)
    mx = j.spec["max_kw"]
    assert min(kw[50:400]) >= 0.65 * mx - 1e-6          # never below the floor while training
    drops = [(kw[i] - kw[i + 1]) / 0.02 for i in range(len(kw) - 1)]
    assert max(drops) <= 0.20 * mx + 1e-6               # falls no faster than 20 %/s
    assert j.burn_kwh > 0


def test_ramp_up_limit_throttles_and_records_it():
    p = {"racks": 1, "start_s": 1, "init_s": 0, "ramp_up_enabled": True, "ramp_up_pct_s": 50}
    j, kw = run_job(p, 5)
    rises = [(kw[i + 1] - kw[i]) / 0.02 for i in range(len(kw) - 1)]
    assert max(rises) <= 0.5 * j.spec["max_kw"] + 1e-6
    assert j.throttled_kwh > 0


# ── power shelf ───────────────────────────────────────────────────────────────

def test_shelf_efficiency_curve_passes_through_its_points():
    s = PowerShelf({"racks": 1, "eff_10_pct": 92, "eff_50_pct": 97.5, "eff_100_pct": 96.5})
    for x, eta in ((0.1, 0.92), (0.5, 0.975), (1.0, 0.965)):
        out = x * s.rated_kw
        assert out / (out + s.loss_at(out)) == pytest.approx(eta, abs=1e-9)


def test_shelf_storage_conserves_energy_and_respects_capacity():
    s = PowerShelf({"racks": 1, "storage_enabled": True, "storage_kj_per_shelf": 0.6})
    s.rack_max_kw = 135
    dt = 0.02 / 3600
    loads = ([120.0] * 50 + [60.0] * 25) * 8
    e0 = s.energy_kj
    psu = []
    for load in loads:
        s.step(load, dt)
        psu.append(s.dc_in_kw)
        assert -1e-9 <= s.energy_kj <= s.capacity_kj + 1e-9
    # what the PSUs delivered plus what the store gave equals what the rack drew
    assert sum(loads) * 0.02 == pytest.approx(sum(psu) * 0.02 + (e0 - s.energy_kj), abs=1e-6)
    # the store is far too small to carry a 0.5 s swing (that would take 30 kJ),
    # but it does stretch the edge: the PSUs never take the 60 kW step at once
    edges = [abs(psu[i + 1] - psu[i]) for i in range(len(psu) - 1)]
    assert max(edges) < 0.6 * 60


def test_shelf_without_storage_passes_load_through():
    s = PowerShelf({"racks": 2})
    assert s.step(200, DT_H) == pytest.approx(200 + s.loss_at(200))
    assert s.store_kw == 0


# ── UPS input smoothing ───────────────────────────────────────────────────────

def test_ups_smoothing_limits_input_ramp_and_uses_the_battery():
    u = UPS({"rated_kw": 1250, "capacity_kwh": 150, "max_c_rate": 8, "smoothing_enabled": True,
             "smoothing_ramp_up_pct_s": 2, "smoothing_ramp_down_pct_s": 2, "smoothing_soc_pct": 85})
    assert u.battery.soc == pytest.approx(0.85)
    ins = [u.step(500.0, DT_H) for _ in range(50)] + [u.step(1000.0, DT_H) for _ in range(50)]
    rises = [(ins[i + 1] - ins[i]) / 0.02 for i in range(len(ins) - 1)]
    assert max(rises) <= 25 + 1e-6
    assert u.smoothing_kw > 0 and u.status == "smoothing"
    assert u.transfers == 0


def test_ups_smoothing_off_is_unchanged():
    a, b = UPS({"rated_kw": 250}), UPS({"rated_kw": 250, "smoothing_enabled": False})
    assert a.step(150, DT_H) == b.step(150, DT_H)


# ── grid metrics ──────────────────────────────────────────────────────────────

def test_spectrum_finds_the_iteration_frequency():
    dt = 0.02
    sq = [1000.0 if (i * dt) % 2.0 < 1.5 else 500.0 for i in range(3000)]
    f, amp = max(spectrum(sq, dt), key=lambda p: p[1])
    assert f == pytest.approx(0.5, abs=0.02)
    assert 200 < amp < 450          # fundamental of a 500 kW, 75 % duty square wave is ~225 kW
    m = metrics(sq, dt)
    assert m["swing_kw"] == pytest.approx(500)


# ── the simulation ────────────────────────────────────────────────────────────

def test_registered_and_described():
    assert "training-grid" in SIMS
    d = tg.describe()
    assert [a["id"] for a in d["model"]["assets"]] == ["UTIL", "MSB", "UPS-1", "PS-1", "TRAIN-1"]
    assert {s["id"] for s in d["scenarios"]} >= {"steady", "steady-smoothed", "lifecycle", "failure"}


@pytest.mark.parametrize("sid", [s["id"] for s in tg.SCENARIOS])
def test_every_scenario_runs_and_serves_the_load(sid):
    r = tg.simulate(sid)
    assert r["summary"]["unserved_kwh"] == 0
    assert len(r["layers"]) == 4
    assert len(r["series"]["t_s"]) == len(r["series"]["grid_kw"])


def test_layers_reduce_the_grid_swing_in_order():
    r = tg.simulate("steady-smoothed")
    swing = [x["swing_kw"] for x in r["layers"]]
    ramp = [x["ramp_up_kw_s"] for x in r["layers"]]
    assert swing[1] < 0.3 * swing[0]          # the GPU floor takes most of it
    assert swing[2] < swing[1]                # the shelf capacitors trim the edges
    assert ramp[3] <= 25 + 1e-6               # the UPS holds its 2 %/s ramp
    assert r["summary"]["gpu_burn_kwh"] > 0


def test_unmitigated_run_is_the_same_in_every_layer():
    r = tg.simulate("steady")
    assert len({round(x["swing_kw"], 6) for x in r["layers"]}) == 1


def test_scenario_editor_is_refused_for_now():
    with pytest.raises(ValueError):
        tg.simulate("steady", custom={})
