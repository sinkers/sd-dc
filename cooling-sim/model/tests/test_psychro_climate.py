"""Phase 0: psychrometrics and the climate file, with its data-quality check."""

import pytest

from dtcool import climate, psychro, synthclimate

from conftest import brief_path, site_data


# ---- psychrometrics against ASHRAE Fundamentals table values

@pytest.mark.parametrize("t, pws", [(0.0, 0.6112), (20.0, 2.3392), (40.0, 7.3849), (-10.0, 0.2599)])
def test_saturation_pressure_table(t, pws):
    assert psychro.p_ws(t) == pytest.approx(pws, rel=2e-3)


def test_standard_pressure():
    assert psychro.pressure_kpa(0) == pytest.approx(101.325)
    assert psychro.pressure_kpa(1000) == pytest.approx(89.88, abs=0.02)


def test_wet_bulb_chart_points():
    # psychrometric chart, sea level: 25 C / 50 % -> 17.9 C; saturated air -> wet bulb = dry bulb
    assert psychro.wet_bulb(25.0, 0.5) == pytest.approx(17.9, abs=0.1)
    assert psychro.wet_bulb(30.0, 1.0) == pytest.approx(30.0, abs=0.01)
    # lower pressure evaporates more readily: a lower wet bulb
    assert psychro.wet_bulb(35.0, 0.2, psychro.pressure_kpa(1500)) < psychro.wet_bulb(35.0, 0.2)


def test_wet_bulb_round_trip():
    w = psychro.w_from_wet_bulb(38.0, 21.0)
    pw = w * 101.325 / (0.621945 + w)
    rh = pw / psychro.p_ws(38.0)
    assert psychro.wet_bulb(38.0, rh) == pytest.approx(21.0, abs=1e-6)


def test_density():
    # dry air at 20 C, 101.325 kPa: 1.204 kg/m3
    assert psychro.density(20.0, 0.0) == pytest.approx(1.204, abs=0.002)


def test_adiabatic_air_off_by_hand():
    # 40 C dry, 20 C wet, 75 %: 40 - 0.75 x 20 = 25 C
    assert psychro.adiabatic_air_off(40.0, 20.0, 0.75) == pytest.approx(25.0)
    # limited to an 11.1 K drop: 28.9 C
    assert psychro.adiabatic_air_off(40.0, 20.0, 0.75, 11.1) == pytest.approx(28.9)
    # the limit does not bind when the pad cannot reach it
    assert psychro.adiabatic_air_off(30.0, 26.0, 0.75, 11.1) == pytest.approx(27.0)


# ---- climate file

def test_csv_round_trip(tmp_path):
    c = synthclimate.generate(site_data("rs-10")["climate"]["synthetic"])
    climate.write(c, tmp_path / "c.csv")
    c2 = climate.load(tmp_path / "c.csv")
    assert c2.t_db == c.t_db and c2.t_wb == c.t_wb


def test_headerless_hour_db_wb(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("\n".join(f"{i + 1},{20 + i % 5},15" for i in range(8760)))
    c = climate.load(p)
    assert c.t_db[:3] == [20.0, 21.0, 22.0] and c.t_wb[0] == 15.0


def codes(c):
    return {f["code"]: f for f in climate.qa(c)}


def test_wrong_length_flagged(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("\n".join(f"{i},20,15" for i in range(100)))
    f = codes(climate.load(p))
    assert f["YEAR_LENGTH"]["severity"] == "error"


def test_wet_bulb_above_dry_bulb_flagged(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("\n".join(f"{i},20,{25 if i == 5 else 15}" for i in range(8760)))
    f = codes(climate.load(p))
    assert f["WB_GT_DB"]["first_hours"] == [6] and f["WB_GT_DB"]["severity"] == "error"


def test_gaps_and_range_flagged(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("\n".join(f"{i},{'' if i == 3 else 20},15" for i in range(8760)))
    f = codes(climate.load(p))
    assert f["GAP"]["count"] == 1 and f["GAP"]["first_hours"] == [4]
    c = climate.Climate([20.0] * 8759 + [75.0], [15.0] * 8760)
    assert codes(c)["OUT_OF_RANGE"]["first_hours"] == [8760]


def test_timestamps_multi_year_and_continuity(tmp_path):
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2019, 12, 31, 14, tzinfo=timezone.utc)      # 00:00 1 Jan 2020 at UTC+10
    n = 8784 + 8760                                             # 2020 (leap) + 2021
    lines = ["time_utc,t_db_c,t_wb_c"]
    for i in range(n):
        lines.append(f"{(t0 + timedelta(hours=i)).isoformat()},{20 + (i % 24) / 2},{15}")
    p = tmp_path / "c.csv"
    p.write_text("\n".join(lines))
    c = climate.load(p, tz_offset_h=10)
    assert [len(y) for y in c.years()] == [8784, 8760]
    assert [y.label for y in c.years()] == ["2020", "2021"]
    assert climate.qa(c) == []
    idx = c.local_index()
    assert idx[0] == (0, 0) and idx[8783] == (11, 365) and idx[8784] == (0, 0)
    # drop an hour: continuity flagged
    del lines[100]
    p.write_text("\n".join(lines))
    assert codes(climate.load(p, tz_offset_h=10))["TIME_STEP"]["first_hours"] == [100]


def test_untimed_multi_year_splits_in_8760():
    c = climate.Climate([20.0 + (i % 24) for i in range(3 * 8760)], [15.0] * (3 * 8760))
    assert len(c.years()) == 3 and c.years()[1].label == "year 2"
    assert climate.design_points(c)["years"] == 3


def test_design_points_from_data_by_hand():
    # 8,760 h: 35 h at 40 C (wb 20), 53 h at 38 C (wb 19), 87 h at 36 C, the rest 20 C
    # 0.4 % = 35th hottest, 1 % = 88th (8,760 x 0.01 = 87.6), 2 % = 175th
    db = [40.0] * 35 + [38.0] * 53 + [36.0] * 87 + [20.0] * (8760 - 175)
    wb = [20.0] * 35 + [19.0] * 53 + [18.0] * 87 + [12.0] * (8760 - 175)
    dp = climate.design_points(climate.Climate(db, wb))
    assert dp["db_0_4pct_c"] == 40.0          # 35th hottest
    assert dp["db_1pct_c"] == 38.0            # 88th hottest
    assert dp["db_2pct_c"] == 36.0            # 175th hottest
    assert dp["mcwb_at_db_0_4pct_c"] == 20.0
    assert dp["extreme_db_c"] == 40.0
    cmp = climate.compare_design(climate.Climate(db, wb), 41.0, 21.0, "stated")
    assert cmp["db_minus_0_4pct_k"] == 1.0 and cmp["wb_minus_mcwb_k"] == 1.0


def test_relative_humidity_column(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("hour,t_db_c,rh\n" + "\n".join(f"{i + 1},25,0.5" for i in range(8760)))
    c = climate.load(p, pressure_kpa=101.325)
    assert c.t_wb[0] == pytest.approx(17.9, abs=0.1)
    with pytest.raises(ValueError, match="pressure"):
        climate.load(p)


def _series(values):
    return climate.Climate([v for v in values], [v - 5 for v in values], source="test")


def test_repeat_check_counts_three_hour_blocks():
    # 8,760 hours built from a 3-hourly series: every aligned block identical
    vals = [10.0 + (i // 3) * 0.001 for i in range(8760)]
    r = climate.check(_series(vals))
    assert r["repeats"]["aligned_3h_identical"] == 2920
    assert r["repeats"]["hours_equal_previous"] == 2920 * 2
    assert r["repeats"]["longest_run"] == 3
    assert any("3-hour" in w for w in r["warnings"])


def test_repeat_check_clean_series():
    r = climate.check(synthclimate.generate(site_data("rs-50")["climate"]["synthetic"]))
    assert r["repeats"]["aligned_3h_identical"] == 0
    assert not any("3-hour" in w for w in r["warnings"])


def test_design_point_reported_against_climate_max():
    vals = [20.0 + (i % 24) * 0.5 for i in range(8760)]   # max 31.5
    vals[4000] = vals[4001] = vals[4002] = 45.0            # peak inside a repeated block
    r = climate.check(_series(vals), design_db=45.0, design_wb=22.0, design_source="observed peak")
    d = r["design"]
    assert d["db_c"] == 45.0 and d["climate_max_db_c"] == 45.0
    assert d["db_is_climate_max"] and d["climate_max_in_repeated_run"]
    assert d["source"] == "observed peak"
    assert any("design dry bulb" in w for w in r["warnings"])


def test_design_below_climate_max_warns():
    r = climate.check(synthclimate.generate(site_data("rs-10")["climate"]["synthetic"]), design_db=30.0,
                      design_wb=20.0)
    assert r["hours_above"]["design_db"] > 0
    assert any("below the climate data" in w for w in r["warnings"])
    assert r["design_vs_data"]["db_minus_0_4pct_k"] < 0


# ---- synthetic climate (synthetic-v1) for the reference sites

@pytest.mark.parametrize("rs", ["rs-10", "rs-50", "rs-500"])
def test_synthetic_design_hour_and_wet_bulb(rs):
    block = site_data(rs)["climate"]["synthetic"]
    c = synthclimate.generate(block)
    assert len(c) == 8760
    # the 0.4 % hour (exceeded by 35 h) is the design dry bulb, to the rounding
    assert climate.percentile_hour(c.t_db, 0.004) == pytest.approx(block["design_db_c"], abs=0.01)
    assert sum(1 for x in c.t_db if x > block["design_db_c"] + 0.01) <= 35
    # wet bulb never above dry bulb; the design hour sits at the design wet bulb
    assert all(wb <= db for db, wb in zip(c.t_db, c.t_wb))
    i = min(range(8760), key=lambda k: abs(c.t_db[k] - block["design_db_c"]))
    assert c.t_wb[i] == pytest.approx(block["design_wb_c"], abs=0.1)
    # annual mean near the stated mean (the AR(1) anomaly averages out)
    assert sum(c.t_db) / 8760 == pytest.approx(block["annual_mean_db_c"], abs=1.0)


def test_synthetic_meta():
    c = synthclimate.generate(site_data("rs-50")["climate"]["synthetic"])
    assert c.meta.source.startswith("synthetic-v1, seed 50") and c.label == "synthetic"
    assert climate.qa(c) == []


def test_synthetic_is_deterministic():
    block = site_data("rs-10")["climate"]["synthetic"]
    a, b = synthclimate.generate(block), synthclimate.generate(dict(block))
    assert a.t_db == b.t_db
    assert synthclimate.generate(dict(block, seed=11)).t_db != a.t_db


def test_synthetic_refuses_incomplete_block():
    with pytest.raises(ValueError, match="design_wb_c"):
        synthclimate.generate({"model": "synthetic-v1", "annual_mean_db_c": 16, "annual_amplitude_k": 6,
                               "diurnal_amplitude_k": 5, "design_db_c": 38, "mean_wb_depression_k": 4, "seed": 1})
