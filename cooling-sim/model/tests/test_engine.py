"""Phase 1: loop, site and engine on the reference sites.

Sizing and single hours are worked by hand from the briefs in the comments;
V5 (energy balance every hour) runs on every reference site.
"""

import json
import math

import pytest

from dtcool import climate, engine, params
from dtcool.params import PendingReference
from dtcool.site import Site

from conftest import brief_path, site_data


def load(rs, **kw):
    return params.load_site(brief_path(rs), **kw)


@pytest.fixture(scope="module")
def results():
    return {rs: engine.run(load(rs)) for rs in ("rs-10", "rs-50", "rs-500")}


# ---- rs-10 by hand
# Racks: 64 x 135 kW at 90 % liquid + 68 x 20 kW air = 10,000 kW.
# FW share = 64 x 135 x 0.9 / 10,000 = 0.7776; CHW share = 0.2224.
# FW heat = 10,000 x 0.7776 + 1 % of IT (CDU pumps) = 7,876 kW
# CHW heat = 2,224 x 1.08 (fan wall fans) = 2,401.92 kW
# storage 5 min ride-through, 30 min recharge: uplift = heat x 5/30

def test_rs10_shares_and_heat():
    s = Site(load("rs-10"))
    fw, chw = s.loops
    assert fw.share == pytest.approx(0.7776) and chw.share == pytest.approx(0.2224)
    assert fw.heat_kw(s.it_kw) == pytest.approx(7876.0)
    assert chw.heat_kw(s.it_kw) == pytest.approx(2401.92)


def test_rs10_sizing_by_hand():
    sz = engine.size(load("rs-10"))["loops"]
    fw, chw = sz["FW"], sz["CHW"]
    # FW: uplift 7,876 x 5/30 = 1,312.67 kW on its own line; peak duty 9,188.67 kW
    assert fw["recharge_uplift_kw"] == pytest.approx(7876 / 6)
    assert fw["peak_duty_kw"] == pytest.approx(7876 * 7 / 6)
    # pads (E2, on above 35 C) at 38 / 23.5: 38 - 0.75 x 14.5 = 27.125 C, under the 11.1 K limit
    assert fw["air_on_c"] == pytest.approx(27.125) and fw["pads_on"]
    # below the 35 C rating ambient: full 1,700 kW; 9,188.67 / 1,700 = 5.41 -> 6 duty, 7 installed
    assert fw["unit_capacity_kw"] == 1700.0
    assert (fw["duty"], fw["installed"]) == (6, 7)
    assert fw["loading_at_n"] == pytest.approx(7876 * 7 / 6 / (6 * 1700))
    assert fw["margin_to_rating_ambient_k"] == pytest.approx(35 - 27.125)
    # CHW: E2 switches on above 38 C, so at exactly 38 C the pads are off and the
    # coil sees 38 C = the rating ambient: 1,000 kW; 2,802.24 / 1,000 -> 3 + 1
    assert not chw["pads_on"] and chw["air_on_c"] == 38.0
    assert chw["peak_duty_kw"] == pytest.approx(2401.92 * 7 / 6)
    assert (chw["duty"], chw["installed"]) == (3, 4)
    assert chw["loading_at_n"] == pytest.approx(2802.24 / 3000)


def test_rs50_dry_cooler_sizing_by_hand():
    sz = engine.size(load("rs-50"))["loops"]["FW"]
    # 370 x 135 kW at 90 % liquid on 49,950 kW: share 0.9; heat 44,955 + 499.5 = 45,454.5 kW
    assert sz["loop_heat_kw"] == pytest.approx(45454.5)
    assert sz["peak_duty_kw"] == pytest.approx(45454.5 * 7 / 6)            # 53,030.25
    # E1 pads at 45 / 22.5: 45 - 0.75 x 22.5 = 28.125, limited to 45 - 11.1 = 33.9 C
    assert sz["air_on_c"] == pytest.approx(33.9)
    # dry cooler: 1,500 kW at 31 C air (37 - 6 K approach) on a 37/47 loop;
    # at 33.9 C: 1,500 x (47 - 33.9) / (47 - 31) = 1,228.1 kW; 53,030 / 1,228 = 43.2 -> 44 + 1
    assert sz["unit_capacity_kw"] == pytest.approx(1500 * 13.1 / 16)
    assert (sz["duty"], sz["installed"]) == (44, 45)


def test_rs10_single_hour_by_hand():
    s = Site(load("rs-10"))
    h = s.hour(10.0, 5.0)
    # both loops in full free cooling at 10 C; fans modulate:
    # FW 37/47: Q_full = Q x 37/15, x = (15/37)^1.25 = 0.3235, x^3 = 0.034 -> floor 0.1
    fw_fan = 0.02 * 7876 * 0.1
    # CHW 23/33: Q_full = Q x 23/15, x = (15/23)^1.25 = 0.5861
    x = (15 / 23) ** 1.25
    chw_fan = 0.02 * 2401.92 * x ** 3
    assert h["comp_kw"] == 0.0
    assert h["unit_fan_kw"] == pytest.approx(fw_fan + chw_fan)
    pump = 0.02 * 7776 + 0.015 * 2224                       # 188.88 kW, on the IT share
    tfan = 0.08 * 2224                                      # 177.92 kW fan walls
    ups_loss = 10000 / 0.965 - 10000                        # 362.69 kW
    mech_ups_loss = pump / 0.97 - pump                      # 5.84 kW
    sub = 10000 + ups_loss + fw_fan + chw_fan + pump + tfan + mech_ups_loss + 80.0
    assert h["pump_kw"] == pytest.approx(pump) and h["terminal_fan_kw"] == pytest.approx(tfan)
    assert h["site_kw"] == pytest.approx(sub / 0.992)       # 10,928 kW
    assert h["site_kw"] == pytest.approx(10928.2, abs=0.1)
    assert h["water_l"] == 0.0


def test_rs50_hot_hour_dry_cooler_floats():
    s = Site(load("rs-50"))
    h = s.hour(46.5, 23.2)
    fw = h["loops"][0]
    # E1 pads: 46.5 - 11.1 = 35.4 C on the coil (0.75 x 23.3 = 17.5 K would exceed the limit);
    # supply floats to 35.4 + 6 = 41.4 C, over the 37 C target
    assert fw.unit.air_on_c == pytest.approx(35.4)
    assert fw.unit.t_supply_achieved_c == pytest.approx(41.4)
    assert fw.over_target and fw.unit.comp_kw == 0.0
    # water: Q / (cp 10 K) x cp x 11.1 / 2,450 x 3,600 x 1.25 at full airflow
    assert fw.unit.water_l == pytest.approx(45454.5 * 11.1 / (10 * 2450) * 4500)


# ---- V5 and the whole-year results

@pytest.mark.parametrize("rs", ["rs-10", "rs-50", "rs-500"])
def test_v5_energy_balance_every_hour(results, rs):
    eb = results[rs]["checks"]["energy_balance"]
    assert eb["pass"] and eb["max_residual_w"] < 1.0


@pytest.mark.parametrize("rs", ["rs-10", "rs-50", "rs-500"])
def test_year_consistency(results, rs):
    r = results[rs]
    s = r["summary"]
    assert s["annual"]["it_mwh"] == pytest.approx(s["it_kw"] * 8760 / 1000)
    assert s["annual"]["pue"] == pytest.approx(s["annual"]["site_mwh"] / s["annual"]["it_mwh"])
    assert sum(m["site_mwh"] for m in r["monthly"]) == pytest.approx(s["annual"]["site_mwh"])
    assert sum(m["water_kl"] for m in r["monthly"]) == pytest.approx(s["water"]["ml_per_year"] * 1000)
    assert s["water"]["ml_per_year"] == pytest.approx(sum(lp["water_ml"] for lp in s["loops"].values()))
    for lp in s["loops"].values():
        assert lp["free_hours"] + lp["mixed_hours"] + lp["mechanical_hours"] == 8760
        assert lp["water_peak_day_kl"] <= 24 * lp["water_peak_hour_kl"] + 1e-9
    # the worst hour is no lower than any steady hour at the design point, when the year is hotter
    assert s["design_point"]["site_kw"] >= s["design_point"]["site_kw_steady"]
    assert s["design_point"]["recharge_uplift_kw"] == pytest.approx(
        sum(u["recharge_uplift_kw"] for u in s["units"].values()))
    json.dumps(r)                                    # JSON-serialisable


def test_rs50_dry_cooler_reports_hours_over_target(results):
    fw = results["rs-50"]["summary"]["loops"]["FW"]
    assert fw["comp_mwh"] == 0.0 and fw["hours_over_target"] > 0
    assert fw["t_supply_max_c"] == pytest.approx(41.4)


def test_e1_uses_more_water_than_e2():
    e1 = engine.run(load("rs-10", sets={"FW.units.adiabatic.strategy": "E1"}))["summary"]["loops"]["FW"]
    e2 = engine.run(load("rs-10"))["summary"]["loops"]["FW"]
    assert e1["water_ml"] > e2["water_ml"] and e1["pad_hours"] > e2["pad_hours"]
    assert e1["comp_mwh"] <= e2["comp_mwh"]


def test_assumptions_and_overrides(results):
    r = engine.run(load("rs-10", sets={"CHW.units.rated_kw": "1200"}))
    used = {u["path"]: u for u in r["assumptions"]["used"]}
    assert used["loops.CHW.units.rated_kw"]["grade"] == "L" and used["loops.CHW.units.rated_kw"]["override"]
    assert "approach_band.eta_carnot" in r["assumptions"]["grade_L_used"]
    assert r["assumptions"]["overrides"] == ["loops.CHW.units.rated_kw=1200"]
    assert "constants.h_fg" in used


def test_null_used_refuses_with_pending_note(tmp_path):
    d = site_data("rs-10")
    d["electrical"]["house_kw"] = {"v": None, "source": "not held", "grade": "L", "pending": "house load schedule"}
    (tmp_path / "site.json").write_text(json.dumps(d))
    with pytest.raises(PendingReference, match="house load schedule"):
        engine.run(params.load_site(tmp_path))


def test_unused_null_is_listed_not_fatal(tmp_path):
    d = site_data("rs-10")
    d["site"]["altitude_m"] = {"v": None, "source": "not held", "grade": "L", "pending": "site survey"}
    (tmp_path / "site.json").write_text(json.dumps(d))
    r = engine.run(params.load_site(tmp_path))
    assert r["assumptions"]["pending_unused"] == [{"path": "site.altitude_m", "pending": "site survey"}]


def test_climate_errors_stop_the_run():
    sf = load("rs-10")
    bad = climate.Climate([20.0] * 8760, [21.0] * 8760)
    with pytest.raises(engine.ClimateError, match="WB_GT_DB"):
        engine.run(sf, clim=bad)


def test_multi_year_spread():
    sf = load("rs-10")
    c1 = engine.load_climate(sf)
    hotter = climate.Climate([t + 1.0 for t in c1.t_db], [t + 0.5 for t in c1.t_wb])
    both = climate.Climate(c1.t_db + hotter.t_db, c1.t_wb + hotter.t_wb, year_labels=["base", "hot"])
    one = engine.run(sf, clim=c1)
    two = engine.run(load("rs-10"), clim=both)
    assert two["summary"]["years"] == 2 and [y["year"] for y in two["years"]] == ["base", "hot"]
    sp = two["spread"]["site_mwh"]
    assert sp["min"] == pytest.approx(one["summary"]["annual"]["site_mwh"])
    assert sp["min"] < sp["max"] and sp["median"] == pytest.approx((sp["min"] + sp["max"]) / 2)
    assert two["summary"]["annual"]["site_mwh"] == pytest.approx(sp["median"])     # mean of two = median
    assert two["summary"]["worst_hour"]["year"] == "hot"
    assert two["summary"]["water"]["peak_hour_kl"] == pytest.approx(two["spread"]["water_peak_hour_kl"]["max"])


def test_hourly_on_request():
    r = engine.run(load("rs-10"), hourly=True)
    assert len(r["hourly"]) == 8760 and set(r["hourly"][0]["loops"]) == {"FW", "CHW"}
    assert "hourly" not in engine.run(load("rs-10"))


def test_climate_file_site(tmp_path):
    """A site file that names a CSV (the private sites' form) runs the same as the generator."""
    d = site_data("rs-10")
    c = engine.load_climate(params.SiteFile(d))
    climate.write(c, tmp_path / "climate.csv")
    d["climate"] = {k: v for k, v in d["climate"].items() if k != "synthetic"}
    d["climate"]["file"] = "climate.csv"
    (tmp_path / "site.json").write_text(json.dumps(d))
    a = engine.run(params.load_site(tmp_path))["summary"]["annual"]["site_mwh"]
    assert a == pytest.approx(engine.run(load("rs-10"))["summary"]["annual"]["site_mwh"])


# Regression pins on the synthetic years. Not hand-checked: they catch drift in the
# engine or the climate generator, and should move only with a reason in the commit.
@pytest.mark.parametrize("rs, pue, water_ml", [("rs-10", 1.10470, 2.2869), ("rs-50", 1.09080, 91.538),
                                               ("rs-500", 1.10600, 79.934)])
def test_regression_pins(results, rs, pue, water_ml):
    s = results[rs]["summary"]
    assert s["annual"]["pue"] == pytest.approx(pue, abs=5e-5)
    assert s["water"]["ml_per_year"] == pytest.approx(water_ml, rel=1e-3)
