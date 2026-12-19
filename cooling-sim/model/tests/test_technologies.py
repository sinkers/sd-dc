"""New heat-rejection technologies, the unit registry, and the technology x climate compare."""

import json
from pathlib import Path

import pytest

from dtcool import compare, schema
from dtcool.brief import convert
from dtcool.units import REGISTRY, AirCooledChiller, EvapFluidCooler, WaterCooledChiller
from dtcool.units.evaporative import water_l

ROOT = Path(__file__).resolve().parents[3]

WC = dict(tower_approach_k=4.0, wse_approach_k=1.5, cond_range_k=5.6, min_condenser_c=15.0, eta_carnot=0.73,
          t_lift_evap=2.0, t_lift_cond=2.0, cop_min=3.0, cop_max=12.0, tower_fan_spec=0.0127, cw_pump_spec=0.015,
          fan_floor=0.1, ua_exp=0.8, latent_fraction=0.8, cycles=4.0, drift_fraction=0.00005)
EV = dict(dry_approach_k=10.0, wet_approach_k=5.5, fan_spec=0.015, spray_pump_spec=0.003, fan_floor=0.1, ua_exp=0.8,
          latent_fraction=0.8, cycles=4.0, drift_fraction=0.00005)


def test_schema_types_match_registry():
    assert set(schema.UNIT_TYPES) == set(REGISTRY)


def test_air_chiller_has_no_free_cooling():
    c = AirCooledChiller(eta_carnot=0.464, t_lift_evap=4, t_lift_cond=12, cop_min=2, cop_max=7, chiller_fan_spec=0.02)
    h = c.hour(1000.0, 23.0, 33.0, 5.0, 3.0)
    assert h.mode == "mechanical" and h.free_fraction == 0.0
    assert h.comp_kw == pytest.approx(1000.0 / c.cop(23.0, 5.0))
    assert h.heat_rejected_kw == pytest.approx(1000.0 + h.comp_kw)


def test_water_cooled_economiser_modes():
    u = WaterCooledChiller(economiser=True, **WC)
    # tower 4 + 4 = 8 C, + 1.5 approach = 9.5 <= 23 supply: full free cooling, fans slow
    free = u.hour(1000.0, 23.0, 33.0, 12.0, 4.0)
    assert free.mode == "free" and free.comp_kw == 0.0 and free.airflow_fraction < 1.0
    # wet bulb 24: tower 28 C + 1.5 < 33 C return -> the exchanger takes part of the load
    assert u.hour(1000.0, 23.0, 33.0, 32.0, 24.0).mode == "mixed"
    # wet bulb 28: tower 32 C + 1.5 >= 33 C return -> mechanical
    mech = u.hour(1000.0, 23.0, 33.0, 34.0, 28.0)
    assert mech.mode == "mechanical" and mech.comp_kw > 0
    assert mech.heat_rejected_kw == pytest.approx(1000.0 + mech.comp_kw)
    assert mech.aux_kw == pytest.approx(0.015 * mech.heat_rejected_kw)
    # the same hour without an economiser never free-cools
    assert WaterCooledChiller(economiser=False, **WC).hour(1000.0, 23.0, 33.0, 12.0, 4.0).mode == "mechanical"


def test_water_cooled_cop_at_rating_point():
    u = WaterCooledChiller(economiser=False, **WC)
    # AHRI 550/590: 6.7 C leaving chilled water, 29.4 C entering condenser water -> COP about 6.28
    assert u.cop(6.7, 29.4) == pytest.approx(6.28, abs=0.02)


def test_tower_water_per_kwh():
    # 1 kWh rejected: 0.8 x 3600 / 2450 = 1.18 L evaporated, plus a third for blowdown at 4 cycles, plus drift
    lit = water_l(1.0, 0.8, 4.0, 0.00005, 5.6)
    assert lit == pytest.approx(0.8 * 3600 / 2450 * (1 + 1 / 3) + 0.00005 * 3600 / (4.186 * 5.6), rel=1e-9)
    assert 1.5 < lit < 1.7


def test_evap_cooler_dry_wet_and_float():
    e = EvapFluidCooler(**EV)
    dry = e.hour(1000.0, 37.0, 47.0, 20.0, 15.0)
    assert dry.water_l == 0.0 and not dry.pads_on and dry.t_supply_achieved_c == 37.0
    wet = e.hour(1000.0, 37.0, 47.0, 35.0, 22.0)
    assert wet.pads_on and wet.water_l > 0 and wet.t_supply_achieved_c == 37.0
    hot = e.hour(1000.0, 37.0, 47.0, 45.0, 33.0)
    assert hot.t_supply_achieved_c == pytest.approx(33.0 + 5.5)


def test_technologies_file_is_graded():
    tech = compare.technologies()
    ids = [o["id"] for o in tech["options"]]
    assert len(ids) == len(set(ids))
    for o in tech["options"]:
        for role in ("liquid", "air"):
            assert o[role]["type"] in REGISTRY


def test_compare_runs_on_reference_site(tmp_path):
    data = convert(json.loads((ROOT / "reference-sites" / "rs-10.brief.json").read_text()))
    clim = ROOT / "cooling-sim" / "climates"
    if not (clim / "melbourne.csv.gz").exists():
        pytest.skip("climates not fetched")
    res = compare.compare(data, None, ["M", "A", "W"], ["melbourne"], climates_dir=clim)
    by = {r["option"]: r for r in res["rows"]}
    assert all(r["energy_balance_pass"] for r in res["rows"])
    assert by["M"]["pue"] > by["A"]["pue"]
    assert by["A"]["water_ml"] == 0 and by["W"]["water_ml"] > 0
    assert res["climates"][0]["years"] == [2022, 2023, 2024]
