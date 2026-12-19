# Cooling sim: hourly heat rejection, PUE, water and peak demand

For an IT load, a set of water loops and their heat-rejection plant, in a
climate: how many units per loop, the site's peak demand at the design point and
in the worst hour of the year, annual energy and PUE, and water by year, month,
day and peak hour. Specification: [SPEC.md](SPEC.md).

**Status: Phases 0 and 1 built.** Site file loader, climate, psychrometrics,
the `approach_band` free-cooling chiller, dry cooler and adiabatic wrapper,
loop, site, engine, CLI `run` and `size`. 84 public tests on the synthetic
reference sites (two more run only with the private data); the private golden figures (V1–V4) all pass locally. Not built
yet: compare and the calculation workbook (Phase 2), server and viewer
(Phase 3), vendor tables and `ua_crossover` (Phase 4), IndustroML and MCP
(Phase 5).

```bash
cd model && python3 -m pytest -q tests                            # standard library + pytest

python3 -m dtcool run  ../../reference-sites/rs-50.brief.json     # summary to stdout, out/rs-50/result.json
python3 -m dtcool size ../../reference-sites/rs-10.brief.json     # design point only
python3 -m dtcool run  <site dir> --set CHW.units.adiabatic.strategy=E1 --set it.kw=8000
python3 -m dtcool check   <site>                                  # validate; list nulls and grade-L values
python3 -m dtcool climate <site>                                  # climate QA and design points from the data
python3 -m dtcool brief   ../../reference-sites/rs-10.brief.json -o out/rs-10   # write the site.json
python3 -m dtcool golden  <private sites dir>                     # V1-V4, or set DTCOOL_SITES_DIR
```

The standard library only. A year is about 0.4 s for two loops.

## Technologies and climates

Heat-rejection units are one file each behind `units/base.Unit`, listed in
`units.REGISTRY` (the site file's `units.type`):

| Type | What it is | Rejects to |
|---|---|---|
| `fc_chiller` | Air-cooled chiller with a free-cooling coil (`approach_band`) | dry bulb |
| `dry_cooler` | Dry cooler; supply floats in hot hours | dry bulb |
| `air_chiller` | Air-cooled chiller, no free cooling | dry bulb |
| `water_cooled_chiller` | Water-cooled chillers, open cooling towers, optional waterside economiser | wet bulb |
| `evap_fluid_cooler` | Closed-circuit cooler: dry in cool weather, sprayed above; supply floats when even wet it cannot hold | dry, then wet bulb |

Adiabatic pads wrap the air-cooled types. Condenser water and spray pumps are
reported as unit auxiliary power; tower and spray water as evaporation plus
blowdown plus drift (`units/evaporative.py`).

`data/technologies.json` defines the options compared: which unit each loop
gets, and the site-level constants of each technology, every one with its
source and grade (most are typical values, grade L, until vendor data
replaces them).

`climates/` holds three years (2022-2024) of hourly weather for eleven public
stations, from Singapore to Helsinki, built from NOAA ISD-Lite (public domain)
by `tools/fetch_isd.py`: gaps interpolated and counted, wet bulb from the
dew point at station pressure, local years whole.

```bash
python3 -m dtcool compare ../../reference-sites/rs-50.brief.json                  # every option x every climate
python3 -m dtcool compare <site> --options A,W --climates phoenix,singapore -o out/cmp
```

Each row holds annual PUE (mean year), design-point and worst-hour PUE,
compressor hours and energy, water (WUE, ML a year, peak day), the liquid
loop's hours over target and over limit, and unit counts. Design dry and wet
bulb for sizing are the highest of the station's years.

## What it computes

Per hour and loop: loop heat (IT share plus parasitic heat landing in the loop),
air on the coil (dry bulb, or the pad air-off temperature), and from the unit
model compressor kW, fan kW, free-cooling fraction, mode, airflow fraction,
achieved supply temperature and water drawn. Per hour for the site: IT +
compressors + unit fans + pumps + fan walls, UPS losses on IT, mechanical UPS
losses on pumps, transformer losses on everything, and house load.

| Formula | Where |
|---|---|
| Free-cooling chiller, `approach_band` (free fraction band, Carnot-fraction COP, fan cube law) | `units/fc_chiller.py` |
| Dry cooler (fixed approach, floating supply, hours over target and over limit) | `units/dry_cooler.py` |
| Adiabatic pre-cooling, strategies E1 / E2 / off, water | `units/adiabatic.py`, `psychro.adiabatic_air_off` |
| Loop heat, parasitics, sizing with the recharge uplift on its own line | `loop.py` |
| Site hour, electrical losses | `site.py` |
| Year run, multi-year spread, monthly, worst hour, design point, V5 checks | `engine.py` |
| Wet bulb from RH and pressure, saturation, density (ASHRAE Fundamentals ch. 1) | `psychro.py` |

The `approach_band` and dry cooler formulations are ported from the reference
options model that earlier site studies used, and reproduce its figures (V1–V4,
run privately).

## Site files

JSON, schema version 1 (`model/dtcool/schema.py`). Every numeric value is a leaf
`{"v": …, "source": …, "grade": H|M|C|L}`; a bare number is refused, except
`schema_version`. `"v": null` means not known: the file loads, the null is
listed, and using it raises `PendingReference` naming its `pending` note. The
few constants the engine uses directly (air cp, latent heat) are listed once,
with sources, in `params.CONSTANTS`. A `--set` override is graded L and marked,
and every result lists each value it used with its source and grade, the
grade-L values among them, the overrides and the unused nulls.

Real sites' files are project data and live in the private config repo, one
directory per site with `site.json`, its climate, `golden.json` and
`golden_cases.json` (how each golden figure is reproduced; `dtcool/golden.py`).

## Reference sites

Public tests run on the three synthetic reference sites in
[`reference-sites/`](../reference-sites/) (10, 50 and 500 MW). `dtcool.brief`
converts a brief to a site file: what the brief states is graded H, what is
derived from it M, and every value the brief leaves to the tools (unit
ratings, coefficients, efficiencies, tariffs) comes from one table,
`brief.DEFAULTS`, graded L and listed in the file's `_converter` note.
`dtcool.synthclimate` generates their climates (`synthetic-v1`: annual and
diurnal cosines with a seeded day-to-day anomaly, warm half stretched so the
0.4 % hour is the design dry bulb and the hottest hour the stated extreme,
wet-bulb depression linear in dry bulb). A run accepts a brief directly.

## Climate data

`climate.py` is the interface weather importers write to:

- `Climate`: hourly `t_db`, `t_wb` (derived from `rh` and pressure when a source
  gives RH), optional `rh` and `pressure_kpa` series, optional `time_utc`
  timestamps with `tz_offset_h` (months and days are counted in local time),
  year labels, and `ClimateMeta` (source, licence, station or grid point,
  lat/lon/elevation, years covered, gaps filled, notes).
- Several years: N × 8,760 or 8,784 h. `years()` splits them (by timestamp, or
  in 8,760 h blocks without); the engine runs each year and the result carries
  `years` and `spread` (min / median / max of annual energy, PUE, water,
  compressor energy, worst-hour kW and peak water), with the summary as the
  mean year and the worst peaks.
- `design_points()`: 0.4 / 1 / 2 % dry bulb, mean coincident wet bulb at the
  0.4 % dry bulb, 0.4 % wet bulb and extremes, from the data (median over
  years); `compare_design()` reports the stated design point against them.
- `qa()`: flags for gaps, out-of-range values, wet bulb above dry bulb,
  timestamp continuity, year length (errors: the run stops) and repeated-value
  runs and aligned 3-hour blocks (warnings: they travel with the result).
- Loaders: CSV (`load()`: plain `hour,db,wb`, or a header naming `time_utc`,
  `t_db_c`, `t_wb_c` or `rh`, `pressure_kpa`, `year`) and the synthetic
  generator. There are no network fetchers here; an importer produces a
  `Climate` or a CSV in this shape.

## Verification

| # | What | Where | Result |
|---|---|---|---|
| — | Unit models, one hour, worked by hand | `tests/test_units.py` | public |
| — | Sizing and single hours on the reference sites, worked by hand | `tests/test_engine.py` | public |
| V5 | Every hour: heat rejected = loop heat + compressor input; site kW = sum of its parts; within 1 W | `tests/test_engine.py`, `checks.energy_balance` in every result | public, all three sites |
| V1–V4 | The reference options model's water, a 7.6 MW site's water, compressor and sizing figures | `tests/test_golden_private.py` with `DTCOOL_SITES_DIR` | private; 26 cases pass, largest gap 0.64 % |

V5 is a bookkeeping check: every term of the site total and of each unit's
heat rejected is accounted for. It does not check the unit physics against an
external reference; V1–V4 check the port against the reference model, which
itself is uncalibrated against vendor data (`CALCS.md` C10: Checked).

## Limits

State these before quoting a number.

- Steady state, hourly. Thermal storage enters only as the recharge uplift on
  the design-point peak; nothing shorter than an hour is modelled.
- Unit physics is the `approach_band` formulation and a linear capacity derate
  above the rating ambient, both grade L until vendor part-load tables exist
  (Phase 4). Fan power scales with the heat rejected, not installed capacity.
- IT load is flat at full load (`it.profile: flat`); no hourly IT profile yet.
- Pump power is fixed per kW of loop heat; the flow increase when a floating
  dry-cooler supply closes the secondary temperature difference is not
  modelled, so dry-cooler sites' hot-hour site kW is slightly low.
- No pipe hydraulics (`liquid-twin/`), hall air (`digital-twin/`,
  `cfd-cabinet-cooling/`), plant geometry (`cooling-model/`, `site-placement/`)
  or grid dynamics (`power-sim/`).
- The brief converter's unit ratings and coefficients are defaults for testing,
  not selections.
