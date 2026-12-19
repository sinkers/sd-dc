# Reference sites

Three synthetic sites that every sd-dc tool is tested against. They are the
standard inputs for the end-to-end service as well: a brief here is the shape of
"a site and some broad requirements".

| Id | IT load | Racks | Site | Climate | Phases | What it exercises |
|---|---|---|---|---|---|---|
| `rs-10` | 10.0 MW | 64 × GB300 NVL72 (135 kW) + 68 × 20 kW air | 160 × 120 m, 1.92 ha | temperate, design 38 °C db | 1 | air path (twin, CFD), small-site runtimes |
| `rs-50` | 49.95 MW | 370 × GB300 NVL72 | 330 × 230 m, 7.59 ha | hot dry, design 45 °C db | 2 × 25 MW | dry-cooler yards, 24 power lineups; same site as `site-placement/example-gb300-50mw` |
| `rs-500` | 499.5 MW | 3,700 × GB300 NVL72 in 10 buildings | 1,200 × 900 m, 108 ha | hot humid, design 36 °C db / 28.5 °C wb | 5 × 100 MW | campus scale, 330 kV substation, staging, water use |

Nothing here describes a real site. The rack figures are published (Lenovo Press
LP2357); every other figure is invented for testing.

## Files

- `<id>.brief.json`: the brief (schema `sd-dc/brief@1`): boundary, setbacks,
  entries, climate parameters, grid, IT by hall and rack type, power and cooling
  requirements, phasing, targets, standards and the deliverables expected.
  It states requirements, not solutions: equipment counts and ratings are for
  the tools to decide.
- Per-tool inputs are generated from the brief, never hand-edited, so the
  three sites stay consistent across tools.

## Climate

Climates are synthetic and deterministic (`model: synthetic-v1`, with a `seed`):
annual and diurnal sinusoids around the mean, scaled so the 0.4 % hour matches
`design_db_c`, with wet bulb from `mean_wb_depression_k`. The generator is
`cooling-sim/model/dtcool/synthclimate.py` (standard library only):

```bash
cd cooling-sim/model
python3 -m dtcool.synthclimate ../../reference-sites/rs-50.brief.json -o rs-50-climate.csv
python3 -c "from dtcool.synthclimate import generate; import json; \
  c = generate(json.load(open('../../reference-sites/rs-50.brief.json'))['climate'])"
```

It stretches the warm half of the year so the 0.4 % hour is `design_db_c` and
the hottest hour `extreme_db_c`, keeps the annual mean, and makes the wet-bulb
depression linear in dry bulb (the mean depression at the mean, design dry bulb
minus design wet bulb at the design dry bulb). Its docstring has the formulas.

`python3 -m dtcool brief <id>.brief.json -o <dir>` writes cooling-sim's
`site.json` from a brief; `python3 -m dtcool run <id>.brief.json` runs it
directly.
