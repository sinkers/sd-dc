import pytest

from dtpower.components.training_job import RACKS
from dtpower.params import resolve
from dtpower.sims import SIMS, site_year as sy


@pytest.fixture(scope="module")
def base():
    return sy.simulate("base")


def test_registered():
    assert SIMS[sy.ID] is sy
    d = sy.describe()
    assert {s["id"] for s in d["scenarios"]} == {"base", "no-floor", "eco", "aggressive"}


def test_price_year_is_365_days_of_5_minute_intervals():
    t, rrp, _ = sy.prices()
    assert len(rrp) == 365 * 288
    assert t[-1] > t[0]


def test_training_fraction_matches_the_component_iteration():
    """2 s iteration: 75 % at 93, 20 % at 45, 5 % at 60 = 81.75 % of max; the floor lifts it."""
    assert sy.training_fraction("gb300-nvl72-142", False) == pytest.approx(0.8175, abs=1e-4)
    assert sy.training_fraction("gb300-nvl72-142", True) > 0.9


def test_interruptions_down_time_matches_rate():
    n = 365 * 288
    down = sy.interruptions(n, per_day=6.5, restart_min=15)
    expect = 6.5 * 15 / (24 * 60)            # fraction of time down
    assert sum(down) / n == pytest.approx(expect, rel=0.1)
    assert sy.interruptions(n, 0, 15) == [0.0] * n


def test_site_draw_is_it_plus_losses_plus_cooling(base):
    y = base["year"]
    it = y["it"]["train_kw"] + y["it"]["support_kw"]
    L = y["losses_at_training"]
    assert y["grid_at_training_kw"] == pytest.approx(it + sum(L.values()) + it * 0.10, rel=1e-6)
    assert 25000 < y["grid_at_training_kw"] < 40000          # a 40 MW site


def test_flat_is_the_baseline_and_responses_cut_cost(base):
    S = base["year"]["strategies"]
    assert S["flat"]["saving"] == 0 and S["flat"]["net"] == 0
    for k in ("cap", "pause", "shave", "combined"):
        assert S[k]["cost"] < S["flat"]["cost"]
    # only the GPU responses lose work; peak shaving does not
    assert S["shave"]["lost_gpu_h"] == S["flat"]["lost_gpu_h"]
    assert S["pause"]["lost_gpu_h"] > S["flat"]["lost_gpu_h"]
    assert S["combined"]["saving"] >= max(S["cap"]["saving"], S["pause"]["saving"]) - 1


def test_peak_shaving_respects_minimum_charge(base):
    S = base["year"]["strategies"]["shave"]
    b = base["year"]["battery"]
    # each shaving period can take at most the energy above the minimum charge
    assert S["shaved_mwh"] * 1000 <= (b["kwh"] - b["floor_kwh"]) * (S["shave_intervals"] + 1)


def test_eco_mode_uses_less_energy():
    a = sy.run_year(resolve(sy.SCHEMA, {}))
    b = sy.run_year(resolve(sy.SCHEMA, {"ups_mode": "eco"}))
    assert b["strategies"]["flat"]["energy_mwh"] < a["strategies"]["flat"]["energy_mwh"]


def test_ffr_follows_the_dip_and_ramp():
    p = resolve(sy.SCHEMA, {"ffr_mw": 10, "ffr_ramp_s": 1.0})
    t = [i * 0.1 for i in range(100)]
    hz = [50.0] * 10 + [49.5] * 90               # a step to the full-response frequency at 1 s
    r = sy.ffr_response(p, t, hz, it_kw=30000, batt_kwh=4000)
    assert r["mw"][9] == 0
    assert r["mw"][15] == pytest.approx(6.0)        # 1 MW per 0.1 s sample from the first low sample
    assert r["peak_mw"] == pytest.approx(10.0)
    off = sy.ffr_response(resolve(sy.SCHEMA, {"ffr_enabled": False}), t, hz, 30000, 4000)
    assert off["peak_mw"] == 0


def test_ffr_never_offers_more_than_the_load():
    p = resolve(sy.SCHEMA, {"ffr_mw": 40})
    r = sy.ffr_response(p, [0, 1, 2], [49.0, 49.0, 49.0], it_kw=5000, batt_kwh=4000)
    assert r["peak_mw"] <= 5.0


def test_site_swing_scales_one_cell(base):
    s = base["swing"]
    assert s["scale"] == 192 / 4
    steady = next(r for r in s["rows"] if r["scenario"] == "steady")["layers"]
    # lock-step square wave: (93 % - 45 %) of 192 x 142 kW, about 13 MW, before any smoothing
    expect = 192 * 142 * (0.93 - 0.45) / 1000
    assert steady[0]["swing_mw"] == pytest.approx(expect, rel=0.05)
    smoothed = next(r for r in s["rows"] if r["scenario"] == "steady-smoothed")["layers"]
    assert smoothed[-1]["swing_mw"] < smoothed[0]["swing_mw"] / 5


def test_rd110_rack_is_in_the_table():
    assert RACKS["gb300-nvl72-142"]["max_kw"] == 142.0
