"""Phase 1 unit models, one hour at a time, each figure worked by hand in the test."""

import math

import pytest

from dtcool.units import Adiabatic, DryCooler, FreeCoolingChiller

AB = dict(formulation="approach_band", fc_approach_full=5.0, fc_approach_zero=2.0, eta_carnot=0.464,
          t_lift_evap=4.0, t_lift_cond=12.0, cop_min=2.0, cop_max=7.0, chiller_fan_spec=0.02,
          fan_floor=0.1, ua_exp=0.8, rated_kw=1000.0, rating_ambient_c=35.0, derate_per_k=0.02)
DC = dict(dc_approach=6.0, dc_fan_spec=0.02, fan_floor=0.1, ua_exp=0.8, rated_kw=1500.0)


def chiller(**kw):
    return FreeCoolingChiller(**{**AB, **kw})


# ---- free-cooling chiller, approach_band, loop 23/33 C

def test_mixed_mode_by_hand():
    # band: full free at air <= 18, none at air >= 31, so 30 C air -> f = (31 - 30) / 13
    f = 1 / 13
    # COP: Te = 19 C = 292.15 K, Tc = 42 C = 315.15 K; 0.464 x 292.15 / 23 = 5.8939
    cop = 0.464 * 292.15 / 23.0
    uh = chiller().hour(1000.0, 23.0, 33.0, 30.0, 20.0)
    assert uh.mode == "mixed"
    assert uh.free_fraction == pytest.approx(f)
    assert uh.comp_kw == pytest.approx((1 - f) * 1000 / cop)        # 156.6 kW
    assert uh.comp_kw == pytest.approx(156.62, abs=0.01)
    assert uh.fan_kw == pytest.approx(20.0)                          # full speed
    assert uh.heat_rejected_kw == pytest.approx(1000 + uh.comp_kw)


def test_mechanical_mode_and_cop_clamps():
    # 45.5 C air: f = 0; COP = 0.464 x 292.15 / (330.65 - 292.15) = 3.521
    uh = chiller().hour(1917.0, 23.0, 33.0, 45.5, 22.0)
    assert uh.mode == "mechanical" and uh.free_fraction == 0.0
    assert uh.comp_kw == pytest.approx(1917.0 / (0.464 * 292.15 / 38.5))   # 544.5 kW
    assert uh.comp_kw == pytest.approx(544.45, abs=0.01)
    # small lift hits cop_max; huge lift hits cop_min
    c = chiller()
    assert c.cop(23.0, 19.0) == 7.0
    assert c.cop(23.0, 120.0) == 2.0


def test_full_free_fans_modulate_by_hand():
    # 10 C air: Q_full = 1000 (33 - 10) / (33 - 18) = 1533.3; x = (1000/1533.3)^1.25 = 0.5864
    x = (1000 / (1000 * 23 / 15)) ** 1.25
    uh = chiller().hour(1000.0, 23.0, 33.0, 10.0, 5.0)
    assert uh.mode == "free" and uh.comp_kw == 0.0
    assert uh.airflow_fraction == pytest.approx(x)
    assert uh.fan_kw == pytest.approx(20.0 * x ** 3)                 # 4.03 kW
    # very cold air: the fan floor binds at 10 %
    assert chiller().hour(1000.0, 23.0, 33.0, -20.0, -22.0).fan_kw == pytest.approx(2.0)


def test_off_at_zero_load():
    assert chiller().hour(0.0, 23.0, 33.0, 30.0, 20.0).mode == "off"


def test_capacity_derate_by_hand():
    c = chiller()
    assert c.capacity_kw(30.0, 23.0, 33.0) == 1000.0                 # below rating ambient
    assert c.capacity_kw(45.5, 23.0, 33.0) == pytest.approx(1000 * (1 - 0.02 * 10.5))   # 790 kW


def test_other_formulation_refuses_until_phase_4():
    with pytest.raises(NotImplementedError):
        chiller(formulation="ua_crossover")


# ---- dry cooler, loop 32/42 C

def test_dry_cooler_holds_and_floats():
    d = DryCooler(**DC)
    # 20 C air (design air 26 C): ratio (42 - 20) / (42 - 26) = 1.375; x = (1/1.375)^1.25
    x = (16 / 22) ** 1.25
    uh = d.hour(1000.0, 32.0, 42.0, 20.0, 15.0)
    assert uh.t_supply_achieved_c == 32.0 and uh.airflow_fraction == pytest.approx(x)
    assert uh.fan_kw == pytest.approx(20.0 * x ** 3)
    # 30 C air: cannot hold 32 C, supply floats to 36 C, fans flat out
    uh = d.hour(1000.0, 32.0, 42.0, 30.0, 18.0)
    assert uh.t_supply_achieved_c == 36.0 and uh.fan_kw == 20.0 and uh.comp_kw == 0.0
    assert uh.heat_rejected_kw == 1000.0


def test_dry_cooler_capacity():
    d = DryCooler(**DC)
    assert d.capacity_kw(26.0, 32.0, 42.0) == pytest.approx(1500.0)
    assert d.capacity_kw(34.0, 32.0, 42.0) == pytest.approx(1500.0 * 8 / 16)


# ---- adiabatic wrapper

def test_water_by_hand():
    # A dry cooler on a 32/42 loop that cannot hold supply even with pads: full airflow, no compressor.
    # 45 C dry / 30 C wet, eff 0.75 -> 33.75 C on the coil (above the 26 C design air), 11.25 K drop
    # water = Q / (cp dT) x cp x 11.25 / h_fg x 3600 x 1.25 = 1000 x 11.25 / (10 x 2450) x 4500 = 2066.3 L/h
    a = Adiabatic(DryCooler(**DC), strategy="E1", effectiveness=0.75, overspray=1.25, air_dT_design=10.0)
    uh = a.hour(1000.0, 32.0, 42.0, 45.0, 30.0)
    assert uh.pads_on and uh.air_on_c == pytest.approx(33.75) and uh.airflow_fraction == 1.0
    assert uh.water_l == pytest.approx(1000 * 11.25 / (10 * 2450) * 3600 * 1.25)
    assert uh.water_l == pytest.approx(2066.33, abs=0.01)
    # 40 / 20: the pads bring the air to 25 C, the cooler holds supply and slows its fans,
    # so the air (and the water) scale by the airflow fraction
    uh = a.hour(1000.0, 32.0, 42.0, 40.0, 20.0)
    x = (16 / 17) ** 1.25
    assert uh.airflow_fraction == pytest.approx(x)
    assert uh.water_l == pytest.approx(1000 * 15 / (10 * 2450) * 4500 * x)


def test_water_includes_compressor_heat_and_airflow():
    a = Adiabatic(chiller(), strategy="E2", switch_on_db_c=35.0, effectiveness=0.75, overspray=1.25,
                  air_dT_design=10.0, max_drop_k=11.1)
    # 45.5 / 22: pads would reach 27.9 C, limited to 45.5 - 11.1 = 34.4 C
    uh = a.hour(1917.0, 23.0, 33.0, 45.5, 22.0)
    assert uh.air_on_c == pytest.approx(34.4)
    cop = 0.464 * 292.15 / (34.4 + 12 - 19)
    assert uh.comp_kw == pytest.approx(1917.0 / cop)                 # 387.5 kW
    assert uh.water_l == pytest.approx((1917.0 + uh.comp_kw) * 11.1 / (10 * 2450) * 3600 * 1.25)


def test_strategies_switch_on():
    kw = dict(effectiveness=0.75, overspray=1.25, air_dT_design=10.0)
    e1 = Adiabatic(chiller(), strategy="E1", **kw)
    e2 = Adiabatic(chiller(), strategy="E2", switch_on_db_c=35.0, **kw)
    off = Adiabatic(chiller(), strategy="off", **kw)
    # 25 C: not full free for a 23/33 loop (full free <= 18 C) -> E1 on, E2 off
    assert e1.hour(1000, 23, 33, 25.0, 15.0).pads_on
    assert not e2.hour(1000, 23, 33, 25.0, 15.0).pads_on
    # 15 C: full free -> E1 off
    assert not e1.hour(1000, 23, 33, 15.0, 10.0).pads_on
    assert e2.hour(1000, 23, 33, 36.0, 20.0).pads_on
    assert not off.hour(1000, 23, 33, 40.0, 20.0).pads_on
    # saturated air: nothing to evaporate into, pads count as off
    assert not e1.hour(1000, 23, 33, 25.0, 25.0).pads_on


def test_legacy_water_basis():
    a = Adiabatic(chiller(), strategy="E1", effectiveness=0.75, overspray=1.25, air_dT_design=10.0,
                  water_basis="loop_heat_full_airflow")
    uh = a.hour(1000.0, 23.0, 33.0, 30.0, 20.0)
    assert uh.water_l == pytest.approx(1000 * 7.5 / (10 * 2450) * 3600 * 1.25)


def test_e2_needs_switch_on():
    with pytest.raises(ValueError):
        Adiabatic(chiller(), strategy="E2", effectiveness=0.75, overspray=1.25, air_dT_design=10.0)
