# Cooling sim: hourly heat rejection, PUE, water and peak demand

Status: specification, December 2026. Phases 0 and 1 are built (see README.md and the review notes in section 15).
This is the public form of the specification: project cases are described generically, and project data lives in
the private config repo.

## 1. What it decides

One question asked of every site, today answered by a hand-built spreadsheet each time:

> For this IT load, these loop temperatures and this heat-rejection plant, in this climate:
> how many units per loop, what is the site peak demand, what is the annual energy and PUE,
> and how much water does it use — by year, month, day and peak hour?

The outputs feed four other places, and the reason this belongs in sd-dc is that today they drift apart:

| Output | Consumer |
|---|---|
| Units per loop at the design ambient, with redundancy | site-placement catalogue and layout (how many chillers to place), cost model |
| Peak site kW at the design point and at the worst hour of the climate year | grid connection check (firm supply), mechanical power train sizing, generator sizing |
| Annual energy, PUE, compressor hours | opex model |
| Water: ML a year, monthly, peak day kL, peak hour kL/h | water supply, storage and connection sizing |

A high-level design for a 7.6 MW site in a hot dry climate prompted this. Its peak demand came from one model (both
loops adiabatic) while its plant list described another (fan-wall loop dry), and the quoted peak was about 2 % low.
One model, read from one description of the plant, removes that class of error.

## 2. Scope

In scope: steady-state hourly (8,760 h) simulation of heat rejection for any number of water loops; unit sizing at a
design ambient; site electrical demand including cooling parasitics and electrical losses; water use of adiabatic
pre-cooling; comparison of configurations; a browser UI; a calculation workbook export.

Out of scope, and the module that owns it:

| Not here | Where |
|---|---|
| Pipe network hydraulics, pump curves, valve authority | `liquid-twin/` |
| Hall air temperatures, rack inlet, recirculation | `digital-twin/`, `cfd-cabinet-cooling/` |
| Plant geometry | `cooling-model/` (FreeCAD), `site-placement/` (yard layout) |
| Grid, UPS, BESS dynamics | `power-sim/` |
| Transients shorter than an hour | not modelled; thermal storage enters only as a recharge factor on the peak (§5.4) |

State these limits in the README, as liquid-twin does.

## 3. Where it lives

```
sd-dc/cooling-sim/                 public, MIT, like the rest of the repo
├── SPEC.md                        this file
├── README.md                      what exists (write as you build)
├── pyproject.toml                 package dtcool; standard library only
├── serve.sh                       viewer and API on http://127.0.0.1:8790/
├── model/dtcool/
│   ├── params.py                  loader: refuses a null, returns value + source + grade
│   ├── climate.py                 8,760 h dry bulb / wet bulb (+ optional pressure); design points
│   ├── psychro.py                 wet bulb, saturation, air density; adiabatic air-off temperature
│   ├── units/                     one file per heat-rejection technology (§5.2)
│   │   ├── base.py                interface: hour(load_kw, t_sup, t_ret, t_db, t_wb) -> UnitHour
│   │   ├── fc_chiller.py          free-cooling chiller (two formulations, §5.2)
│   │   ├── dry_cooler.py
│   │   └── adiabatic.py           pre-cooling wrapper for any air-cooled unit
│   ├── loop.py                    a loop: heat source, temperatures, units, redundancy, storage
│   ├── site.py                    loops + parasitics + electrical losses -> site hour
│   ├── engine.py                  year run, design-point sizing, aggregation
│   ├── compare.py                 n configurations, one climate, side by side
│   ├── export_xlsx.py             calculation workbook (§7.2); openpyxl is an optional extra
│   ├── industroml.py              read loops and plant from a model; write results back (§8)
│   ├── server.py                  HTTP API (§9)
│   └── __main__.py                CLI
├── model/tests/
└── viewer/                        static, vanilla JS, shares ui/theme.css conventions with power-sim (§10)

<private config repo>/cooling-sim/<site>/   project data, never in the public repo
├── site.json                      loops, plant, IT load, tariffs, every value with source and grade
├── climate.csv                    8,760 h (or several years)
├── golden.json                    figures the site's issued documents quote, for regression
└── golden_cases.json              how dtcool reproduces each golden figure (dtcool.golden)
```

Public tests run on the synthetic reference sites in `reference-sites/` (rs-10, rs-50, rs-500), converted from their
briefs by `dtcool.brief`, with climates from `dtcool.synthclimate`.

Follow power-sim's conventions: standard library only for the engine and server (a year is 8,760 × a few loops of
arithmetic; numpy is not needed), plain HTTP, no session state, deploy to the twin box beside `/power/` and `/loop/`
as `/cooling/`.

## 4. Parameters

Copy liquid-twin's discipline (`liquid-twin/loop/dtloop/loop_params.json`, `params.py`):

- Every number in a site file carries `source` and `grade`: H primary document, M derived with stated assumptions,
  C carried from a superseded source, L engineering judgement or placeholder.
- `null` means not known. `params.py` raises rather than substituting a default, and names the `pending` note.
- The UI shows grade beside every value and lists every L-grade value that affects the current result (§10.4).

### 4.1 Site file schema (JSON)

```jsonc
{
  "schema_version": 1,
  "site": {"id": "example", "name": "Example site", "altitude_m": {"v": 275, "source": "...", "grade": "M"}},
  "climate": {"file": "climate.csv", "source": "national met service station, observed year", "grade": "H",
              "design_db_c": {"v": 45.5, "source": "design to the observed peak", "grade": "H"},
              "design_wb_c": {"v": 22.2, "source": "ASHRAE 0.4 % wet bulb for the nearest station", "grade": "H"}},
  "it": {"kw": {"v": 7620, "source": "...", "grade": "M"}, "profile": "flat"},
  "loops": [
    {"id": "HT", "role": "facility water to CDUs",
     "heat": {"share_of_it": {"v": 0.767, ...}, "extra_fraction_of_it": {"v": 0.01, ..., "note": "CDU pumps"}},
     "t_supply_c": {"v": 37, ...}, "t_return_c": {"v": 47, ...},
     "units": {"type": "fc_chiller", "formulation": "approach_band", "model": "free-cooling chiller, 1.7 MW class",
               "rated_kw": {"v": 1744, ...},
               "rating_ambient_c": {"v": 35, "grade": "L", "pending": "vendor rating condition", ...},
               "derate_per_k": {"v": 0.02, "grade": "L", ...},
               "adiabatic": {"enabled": true, "effectiveness": {"v": 0.75, ...}, "max_drop_k": {"v": 11.1, "source": "vendor brochure", ...},
                             "strategy": "E2", "switch_on_db_c": {"v": 35, ...}, "overspray": {"v": 1.25, "grade": "L", ...}},
               "redundancy": {"n_plus": {"v": 1, ...}}},
     "storage": {"ride_through_min": {"v": 5, ...}, "recharge_min": {"v": 30, "grade": "L", ...}},
     "parasitics": {"pump_kw_per_kw": {"v": 0.02, ...}}},
    {"id": "LT", "role": "chilled water to fan walls", "...": "..."}
  ],
  "approach_band": {"fc_approach_full": {...}, "...": "site-wide technology constants"},
  "electrical": {"ups_eff": {"v": 0.965, ...}, "mech_ups_eff": {"v": 0.97, ...}, "tx_eff": {"v": 0.992, ...}, "house_kw": {"v": 60, ...}},
  "supply": {"firm_kw": {"v": 9500, "source": "network offer, 10 MVA x 0.95"}, "flexible_kw": {"v": 15000, ...}},
  "tariffs": {"energy_per_mwh": {"v": 149, ...}, "water_per_kl": {"v": 4, ...}}
}
```

`...` inside a value stands for its `source` and `grade`: as built, every numeric leaf carries both (section 15, R7).
The schema as implemented is documented in `model/dtcool/schema.py`.

Loops are a list, not a fixed HT/LT pair: a site may have one loop (dry coolers only), two (RD110), or more.

## 5. Engine

### 5.1 Per hour, per loop

1. Heat to the loop: `Q = IT(h) × share + parasitic heat that lands in this loop` (fan wall fans in the air loop,
   CDU pumps in the facility loop).
2. Air temperature entering the coil: dry bulb, or the adiabatic air-off temperature when pads are on (§5.3).
3. The unit model returns, for the whole bank of duty units: compressor kW, fan kW, free-cooling fraction, mode
   (`free | mixed | mechanical | off`), airflow fraction, achieved supply temperature (dry coolers can float).
4. Water drawn, when pads are on (§5.3).

Site hour: IT + cooling (compressors, unit fans, fan walls, pumps) + electrical losses (UPS on the IT path, mech UPS
on the critical mech path, transformer losses on everything) + house load. PUE = site / IT.

### 5.2 Unit models

Interface (`units/base.py`):

```python
@dataclass
class UnitHour:
    comp_kw: float; fan_kw: float; free_fraction: float; mode: str
    airflow_fraction: float; t_supply_achieved_c: float; air_on_c: float
class Unit(Protocol):
    def hour(self, q_kw, t_sup, t_ret, t_db, t_wb) -> UnitHour: ...
    def capacity_kw(self, t_air_on, t_sup) -> float: ...        # for sizing
```

**Free-cooling chiller.** Two formulations already exist in earlier work and they disagree in structure. Implement both
behind the interface and select per unit with `formulation`:

- `approach_band` — the reference options model's method. Full free cooling when air ≤ supply − `fc_approach_full` (5 K); none when
  air ≥ return − `fc_approach_zero` (2 K); linear between. Compressor COP from a Carnot fraction
  (`eta_carnot` 0.464, calibrated to a vendor EER of 4.39 at 35 °C), lift = (air + 12 K) − (supply − 4 K), capped
  `cop_min` 2.0 to `cop_max` 7–8. Fans at full speed in mixed and mechanical mode; cube law with a 10 % floor in
  free mode. Source: the reference options model (an hourly options script kept in the private config repo),
  functions `cop`, `fc_chiller`.
- `ua_crossover` — liquid-twin's method (`liquid-twin/loop/dtloop/chiller.py`): `Q_free = UA × (T_return − T_air)`,
  crossover ambient falls with load. Better physics; its UA, fan and COP constants are grade L.

Phase 1 ports `approach_band` exactly and pins it with golden tests (§11). `ua_crossover` comes in Phase 4 together
with vendor part-load data. Do not import from liquid-twin (it depends on numpy); copy the regime logic and add a test
that the two packages agree at the same inputs, so they cannot silently diverge.

**Vendor curves (Phase 4).** A unit may carry a performance table: capacity and input power against air-on
temperature and leaving water temperature, as vendors publish. When present it overrides the formulation for capacity
and power; interpolate bilinearly, never extrapolate (raise, and report the out-of-table hours).

**Dry cooler.** The reference options model's `dry_cooler`: fixed approach at full airflow (6 K), fan power cube law, supply floats above the
target when air > target − approach. Report hours over target and over the hard limit (e.g. TCS 45 °C) as outputs —
this is what makes a dry-cooler-only option visible as unacceptable rather than silently cheap.

**Capacity at temperature.** Linear derate above the rating ambient, `capacity = rated × (1 − derate_per_k ×
max(0, air_on − rating_ambient))`. Grade L until vendor curves exist.

### 5.3 Adiabatic pre-cooling

```
t_air_on = t_db − eff × (t_db − t_wb),  limited to  t_db − max_drop        (pads on)
m_air    = (Q + comp_kw) / (cp × dT_air_design) × airflow_fraction         [kg/s]
water    = m_air × cp × (t_db − t_air_on) / h_fg × 3600 × overspray        [L/h]
```

cp 1.006 kJ/kg·K, h_fg 2,450 kJ/kg, dT_air_design 10 K (grade L), overspray 1.25 (grade L).

Strategies:

- `E1` economiser-extending: pads on whenever the dry unit would not be in full free cooling.
- `E2` capacity-only: pads on above `switch_on_db_c` only.
- `off`.

Add wet-bulb from relative humidity and pressure in `psychro.py` for climate files that carry RH instead of WB.

### 5.4 Sizing at the design point

Per loop, at `design_db_c` and `design_wb_c` (and pads per the unit's strategy at that point):

```
peak duty      = loop heat at full IT × (1 + ride_through_min / recharge_min)    # storage recharge (RD110: 5 min)
                                                                                   # reported as its own line
air on coil    = t_db, or adiabatic air-off at design WB, limited by max_drop
unit capacity  = capacity_kw(air on, t_supply)
duty units     = ceil(peak duty / unit capacity);  installed = duty + n_plus
loading at N   = peak duty / (duty units × unit capacity)
```

Report two peak site demands and say which is which:

- **Design point**: every loop at design dry bulb / wet bulb, full IT, storage recharging.
- **Worst hour of the climate year**: from the 8,760 h run.

Also report: units per loop, loading at N, and the margin to the unit's rating ambient.

### 5.5 Outputs (`engine.run(site) -> Result`, JSON-serialisable)

- `summary`: IT kW; units per loop (duty, installed, loading); design-point site kW and PUE; worst-hour site kW, PUE,
  dry bulb; annual MWh, PUE, cost; compressor hours per loop; free-cooling hours; water ML/yr, peak day kL,
  peak hour kL/h, pad hours per loop; hours over supply target and over hard limit; site kW ÷ firm supply.
- `monthly`: energy, water, compressor hours, pad hours.
- `hourly`: 8,760 rows (t_db, t_wb, per loop mode, comp, fans, water, achieved supply; site kW). Return it on request
  only (it is ~1 MB as JSON).
- `assumptions`: every parameter used, with value, source, grade; the list of grade-L values that move the summary.
- `checks`: energy balance per hour closes (§11); no unit out of table; no null used.

## 6. CLI

```
python3 -m dtcool run      <site dir>                     # summary to stdout, result.json to out/
python3 -m dtcool size     <site dir>                     # design point only
python3 -m dtcool compare  <site dir> --set LT.units.adiabatic.enabled=true --set LT.units.adiabatic.strategy=E2
python3 -m dtcool xlsx     <site dir> -o <workbook>.xlsx
```

`--set path=value` overrides any parameter, as power-sim does; overridden values are graded `L (override)` in the output.

## 7. Exports

### 7.1 JSON

As §5.5.

### 7.2 Calculation workbook

The checking artefact for engineers. Reproduce the structure of the reference adiabatic water model workbook (kept
in the private config repo): Read me, Inputs (one cell per parameter, source and
grade beside it), Hourly (8,760 rows of live formulas, not values), Results, Monthly, Sizing, Check. The Check sheet
compares the workbook's own formula results to the Python engine's figures, so a reviewer can see the two agree.

Build from the house Excel master in the private config repo (not in the public repo); fall back to a plain workbook when
the template is absent. openpyxl is an optional dependency (`pip install .[xlsx]`).

## 8. IndustroML

Read: loops and heat-rejection assets from an IndustroML model (asset kinds for chiller, dry cooler, pump skid, storage
tank, fan wall; loop as a connection set with supply and return temperatures). Where the schema lacks an attribute
(loop temperatures, rating ambient, adiabatic effectiveness, strategy), carry it in attributes and record a gap the way
the brief-to-3d skill records G1–G5. Never edit the schema.

Write back: per loop `units_installed`, `units_duty`, `loading_at_n`; site `peak_kw_design`, `peak_kw_worst_hour`,
`annual_mwh`, `water_ml_per_year`, `water_peak_kl_per_h`. site-placement reads `units_installed` to know how many
chillers to place.

## 9. API (server.py)

Plain HTTP, standard library, power-sim's shape:

```
GET  /healthz
GET  /api/sites                          ids and names of site files the server can see
GET  /api/sites/<id>                     the site file, with grades
GET  /api/sites/<id>/climate             8,760 h t_db, t_wb (for the heat map), design points
POST /api/run       {"site": id, "set": {...}, "hourly": false}          -> Result
POST /api/size      {"site": id, "set": {...}}                           -> sizing only
POST /api/compare   {"site": id, "configs": [{"name":..., "set": {...}}, ...]}  -> [Result.summary, ...]
GET  /api/units                          unit types and their parameter schemas (drives the editor)
POST /api/export/xlsx  {"site": id, "set": {...}}  -> workbook bytes
```

A year runs in well under a second in pure Python (8,760 × loops); every edit in the UI re-runs. If profiling shows
otherwise, cache climate and precompute per-hour constants, not results.

Also expose an MCP tool surface consistent with cable-sizing's `mcp_server.py`: `cooling_run`, `cooling_size`,
`cooling_compare`, each taking a site id and overrides and returning the summary.

## 10. UI

Static viewer under `viewer/`, vanilla JS, no build step, same structure and theme conventions as
`power-sim/viewer/` (header bar, tabs, `ui/` components, `views/`). Desktop first; usable on a tablet.

### 10.1 Configure

- Site picker. Climate panel: 365 × 24 heat map of dry bulb (and a toggle to wet bulb), design dry bulb and wet bulb
  marked; annual hours above chosen thresholds.
- IT load (kW) and liquid share. Flat or profile.
- Loop cards, one per loop: supply/return temperature, heat source share, unit technology (free-cooling chiller,
  dry cooler), model and rating, rating ambient, derate, adiabatic on/off with effectiveness, max drop and strategy,
  redundancy, storage minutes. A card shows its own live result line: `5 units (4+1), 83 % at N, 388 kW comp at
  45.5 °C, 1.31 ML/yr`.
- Supply: firm and flexible kW.

### 10.2 Results

- KPI tiles: units per loop; design-point site kW against firm supply (with the percentage); worst-hour site kW;
  annual PUE; water ML/yr; peak hour kL/h; compressor hours.
- Mode heat map per loop: 365 × 24, colour by free / mixed / mechanical / pads on.
- Site power duration curve with the firm supply line.
- Monthly bars: energy and water.
- Design-point table: per loop duty, air on coil, unit capacity, units, loading.

### 10.3 Compare

Up to four configurations side by side (named; created by "duplicate and change"). Diff table of every summary figure;
overlaid duration curves; monthly water bars grouped. The fan-wall question that prompted this tool — dry versus adiabatic E2
versus adiabatic E1 on the LT loop — must be answerable in two clicks.

### 10.4 Assumptions

Every parameter in use: value, unit, source, grade, overridden or not. Filter to grade L. A banner on the Results tab
counts the grade-L values that move the summary by more than 1 % (perturb each by ±10 % and re-run; this is cheap).

### 10.5 Export

Download result JSON and the calculation workbook.

## 11. Verification

| # | Test | Reference | Tolerance |
|---|---|---|---|
| V1 | `approach_band` port reproduces the reference options model's options B and C water at 7.5 MW, TCS 35 (and B at TCS 40) | reference options model results (private `golden.json`) | 0.1 % |
| V2 | 7.6 MW hot-dry site, 3 pods, TCS 40: HT-only water under E1 and E2, peak hour, peak day, pad hours, both-loop water | reference adiabatic water model | 0.5 % (hours exact) |
| V3 | Same site, fan-wall loop at the 45.5 °C design: compressor kW dry and adiabatic with an 11.1 K limit; annual compressor MWh and water | an earlier analysis | 1 % |
| V4 | Same site, sizing: HT 5 (4+1), LT 4 (3+1) at 81.4 % loading, peak duty per loop | the site's sizing workbook | exact counts, 0.1 % |
| V5 | Energy balance: every hour, heat rejected = loop heat + compressor input, and site kW = the sum of its parts, within 1 W | — | 1 W |
| V6 | Python engine and exported workbook agree on every summary figure | workbook Check sheet | 0.01 % |
| V7 | RD110 calibration target: 11,000 kW facility peak at 7,536 kW IT, Paris, Uniflair XRAF4242A/3612A | RD110DS Rev 3 | report the gap; a Paris climate file is needed (open item) |
| V8 | liquid-twin `ua_crossover` and dtcool agree at identical inputs | liquid-twin chiller tests | 0.1 % |

V1–V4 figures are private: they run from `golden_cases.json` in the private config repo when `DTCOOL_SITES_DIR`
points at it, and skip otherwise. Public CI runs V5 and the hand-checked unit tests on the synthetic reference sites.

Add V1–V6 in Phase 1–2; V7–V8 in Phase 4. Register the module in `CALCS.md` as C10 with status Checked until V7
passes, then Calibrated.

## 12. What is delivered with this spec

Private (config repo, `cooling-sim/<site>/`): the climate file, the reference options model and adiabatic water model
scripts and workbook, `golden.json` and a seed site file for the 7.6 MW hot-dry case. Public: the reference sites in
`reference-sites/`, which every test here runs on.

## 13. Phasing

| Phase | Content | Done when |
|---|---|---|
| 0 | `params.py`, `climate.py`, site schema, project seed validated | loader refuses nulls; the project site loads |
| 1 | Unit interface; `approach_band` chiller, dry cooler, adiabatic; loop, site, engine; CLI `run`, `size` | V1–V5 green |
| 2 | Compare; workbook export | V6 green |
| 3 | Server and viewer (Configure, Results, Compare, Assumptions); deploy to `/cooling/` | the fan-wall comparison reproduces in the UI |
| 4 | Vendor performance tables; `ua_crossover`; Paris climate and RD110 calibration | V7 reported, V8 green |
| 5 | IndustroML read and write-back; MCP tools; site-placement reads unit counts | a site's chiller count flows from dtcool into site-placement without a hand edit |

## 14. Open items

| # | Item | Owner |
|---|---|---|
| OI-1 | Part-load performance tables for the free-cooling chillers in use (with adiabatic); rating condition of the HT chiller's catalogue figure | project / vendors |
| OI-2 | Fan wall loop chiller rating at 23/33 °C (no published second water condition) | project / vendor |
| OI-3 | Adiabatic pad effectiveness and overspray from a vendor (0.75 and 1.25 are grade L) | project / vendor |
| OI-4 | Paris and Singapore hourly climate files for the RD110 calibration (V7) | agent |
| OI-5 | IndustroML attributes for loops and heat rejection (gaps to record, schema not edited) | agent |
| OI-6 | Hourly IT load profile; flat full load is the design assumption | project |
| OI-7 | A project climate file was reported to repeat values within 3-hour blocks; `climate.qa()` now reports repeated runs and aligned 3-hour blocks so this is checked per file (section 15, R4) | project |

## 15. Review notes (Phases 0 and 1, as built)

| # | Issue | Resolution |
|---|---|---|
| R1 | The spec placed project names and file names in the public tree | This file is the neutral form; the original stays in the private config repo. Project data (site files, climate, golden figures, source scripts) is private. Ported formulas cite "the reference options model". |
| R2 | Golden figures are private, so public CI cannot run V1–V4 | Public tests run on the synthetic reference sites (`reference-sites/`, via `dtcool.brief` and `dtcool.synthclimate`): hand-worked sizing and single hours, V5 every hour on every site, and regression pins. V1–V4 run from the private `golden_cases.json` through a generic runner (`dtcool.golden`, `python3 -m dtcool golden`), skipping without `DTCOOL_SITES_DIR`. |
| R3 | Does the project seed validate, and where does it differ from the schema? | The seed fails only on bare `redundancy.n_plus`. It also differs in layout: an air-loop heat extra named for that loop (now `extra_fraction_of_share`), `cop_max` keyed HT/LT in a site block (now per unit), global HT/LT pump figures (now per loop `parasitics`), no fan wall parasitic (added from the reference model's figure), `air_dT_design` in the chiller block (now a site `adiabatic` block). The completed private site file lists each change; its one null (altitude) stays null with its `pending` note and is not used. Nulls load, and refuse with the `pending` note when used. |
| R4 | A climate file may repeat values in 3-hour blocks | `climate.qa()` flags repeated runs and aligned 3-hour blocks (warning, not error) and the report gives the design point's source against design points computed from the data. The private file checked here shows 5 of 2,920 aligned blocks with a repeated dry bulb and a longest identical run of 7 h; the design dry bulb is the file's maximum, not in a repeated run. |
| R5 | `peak duty = heat × (1 + ride_through / recharge)` hides the recharge uplift | Implemented as specified; `recharge_uplift_kw` is reported per loop and in total, with the design-point site kW both steady and recharging. |
| R6 | V3's source is an analysis, not a calculation record | Treated as indicative unless reproduced within 1 %: all seven V3 figures reproduce within 0.7 %, so they are hard cases. |
| R7 | The example put sources on only some values | Every numeric leaf needs `source` and `grade`; the only exceptions are `schema_version` (`params.BARE_NUMERIC_ALLOWED`) and the physical constants in `params.CONSTANTS`, which carry their own source. |

Further decisions taken while building:

- Loops are a list, so per-loop items (cop_max, pump and terminal-fan power, supply limit) sit on the loop or unit;
  technology constants sit in site-level blocks (`approach_band`, `dry_cooler`, `adiabatic`) that a unit can override.
- A key that may be absent means "not applied" (no storage, no pad drop limit), never a hidden default.
- `adiabatic.water_basis: loop_heat_full_airflow` reproduces the reference options model's option C, which took the
  condenser air mass from the loop heat at full airflow; the default is the section 5.3 formula.
- Dry cooler sizing uses the same coil relation as the hourly model: capacity at full airflow scales with
  (return − air) / (return − design air).
- The reference model's pump flow increase when a floating supply closes the secondary ΔT is not ported (it moves
  site kW on dry-cooler hours over target, not water or sizing).
- Climate is multi-year ready: timestamps (UTC with a local offset), metadata, design points from the data and a QA
  pass; the engine runs each year and reports the spread.
