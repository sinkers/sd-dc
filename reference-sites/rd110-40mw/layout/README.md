# RD110 × 4 (40 MW) rack and hall layout

The site has four identical halls. Each hall is one Schneider Electric Reference Design 110 block ("10 MW GB300"), and
each block holds 48 NVIDIA GB300 NVL72 racks laid out by dcforge. Across the site that is **192 GB300 NVL72 racks
(13,824 GPUs)** at **27.26 MW of AI rack load** (142 kW per rack). With dcforge's network, management and storage racks
added, the IT design load is **30.86 MW**.

The RD110 design basis comes from the RD110_2.2 electrical one-line (R0, se.com), as read into IndustroML: 6 rack
groups of 16 positions per block, 4 × 800 A busways (A–D) per group, 8 × 63 A feeds per AI rack (two from each
busway), and 4 UPS lineups A–D of 3 × 1 MW each.

## Files

| File | What |
|---|---|
| `request.json` | dcforge request for one hall (the same for all four) |
| `layout.json`, `index.html` | `refarch.py generate` output for one hall (`sd-dc/rack-layout@0.2`) and its single-page view |
| `industroml.json` | `to_industroml.py` export of the hall (IndustroML 0.2); `ontology.py check` passes, 18 relations hold |
| `viewer/` | static viewer (`viewer/build.py`); open `viewer/index.html`. `layout.json` there is a link to `../layout.json` |
| `racks.json` | power-simulation input: every AI rack in H1–H4, plus support racks; written by `make_racks.py` |
| `make_racks.py` | builds `racks.json` from `layout.json` (standard library only) |
| `rack-elevation-gb300-nvl72.png` | dcforge viewer elevation of rack C01 |
| `hall-floor.png` | dcforge viewer floor plan of one hall |

## How it was made

```sh
export DCFORGE_DATA=<dcforge-data checkout>          # v0.1.0, 798646d
python3 dcforge/tools/refarch.py generate --request reference-sites/rd110-40mw/layout/request.json \
    --arch nvidia-dgx-superpod-gb300 --sus 6 --out reference-sites/rd110-40mw/layout
INDUSTROML_DIR=<industroml checkout> python3 dcforge/tools/to_industroml.py \
    reference-sites/rd110-40mw/layout/layout.json -o reference-sites/rd110-40mw/layout/industroml.json --industroml-check
python3 dcforge/tools/viewer/build.py --layout reference-sites/rd110-40mw/layout/layout.json \
    reference-sites/rd110-40mw/layout/viewer
python3 reference-sites/rd110-40mw/layout/make_racks.py
```

- **Architecture:** `nvidia-dgx-superpod-gb300` (NVIDIA DGX SuperPOD with DGX GB300 NVL72, Quantum-X800 XDR). One SU is
  8 NVL72 racks, so the 6 SU in a hall map onto RD110's 6 groups of 8 AI racks. The other GB300 option,
  `nvidia-enterprise-ra-gb300-nvl72`, stops at 8 racks.
- **One generate, four halls:** dcforge lays out one hall per run, and the SuperPOD architecture tops out at 16 SU. The
  four halls are therefore instances (H1–H4) of the same layout. The run is deterministic.
- **Power:** `power.trains` A–D with `rack_feed: from-trains`, so each rack's 8 power shelves split into four pairs,
  one pair per lineup. That is RD110's "two from each of busways A–D". `topology` is recorded as
  `distributed-redundant` and `train_rating_kw` is 3,000 (3 × 1 MW per lineup).
- **Rows:** `racks_per_row: 8`, so each compute row is one RD110 rack group's eight AI racks on its own four busways.

## Counts and power

| | Per hall | Site (4 halls) |
|---|---|---|
| GB300 NVL72 AI racks | 48 (6 SU) | 192 |
| GPUs | 3,456 | 13,824 |
| AI rack load at 142 kW | 6,816 kW | 27,264 kW |
| AI rack idle (estimate, 30 %) | 2,045 kW | 8,179 kW |
| dcforge network racks | 40 | 160 |
| dcforge management + storage racks | 3 | 12 |
| Support rack design load (dcforge) | 900 kW | 3,599 kW |
| IT design load (dcforge) | 7,716 kW | 30,863 kW |
| IT nameplate (dcforge) | 7,828 kW | 31,312 kW |
| RD110 IT load (48 × 142 + 48 × 15 kW) | 7,536 kW | 30,144 kW |
| Heat to liquid / air (dcforge) | 5,794 / 1,922 kW | 23,174 / 7,688 kW |

The lineup loads per hall are 1,979 / 1,979 / 1,879 / 1,879 kW (A–D). With one lineup lost the worst case is 2,705 kW,
inside the 3,000 kW lineup rating. Each compute-row busway carries 284 kW (379 kW with one lineup lost). An RD110
group busway carries 314 kW (1,256 kW / 4). An 800 A busway at 400 V is about 554 kVA.

**Rack figure used:** 142 kW per GB300 NVL72 throughout (`max_kw`). This is RD110's figure and the NVIDIA Enterprise
RA's "up to 142 kW", and it matches dcforge's catalogue nameplate. The 135 kW TDP published by an OEM is dcforge's `typical_kw`
and is not used here. GB300 idle power is not published. `idle_kw` = 0.30 × 142 = 42.6 kW, taken from NVIDIA's
"idle ... around 30 %" (see `power-sim/docs/research/nvl72-power-smoothing.md`).

### Network racks: dcforge against RD110

| | RD110 | dcforge |
|---|---|---|
| Non-AI racks per hall | 48 networking racks (8 per group of 16) | 40 network + 3 management/storage = 43 |
| kW per networking rack | 15 | 21.25 design (8.8 typical) |
| Total per hall | 720 kW | 900 kW |

dcforge sizes the fabrics from the NVIDIA DGX SuperPOD GB300 RA (https://docs.nvidia.com/pdf/dgx-spod-gb300-ra.pdf).
That RA publishes scaling tables only for 2, 4, 8 and 16 SU, so for 6 SU dcforge takes the 8 SU row: 64 InfiniBand
leaves, 36 spines, 36 converged leaves and 12 converged spines. The layout keeps dcforge's figure.

## Hall geometry (dcforge, per hall)

- **Footprint:** 9.2 m × 32.4 m = 298 m², with a 1.2 m perimeter included.
- **Racks:** 600 × 1200 mm, 48U.
- **Rows:** 12 rows, alternating front N/S.
  - Rows A–F are compute: 8 racks each, plus 2 in-row CDUs of 1.0 m each (1 + 1 spare), so 6.8 m long.
  - Rows G–K are network, management and storage: 8 racks each, 4.8 m.
  - Row L has 3 racks.
- **Aisles:** 1.2 m. The 6 hot aisles are contained (HAC); the 7 cold aisles are open.
- **Busways:** 4 overhead busways (A–D) per row, 48 per hall.
- **CDUs:** 12 per hall, using dcforge's default 1.8 MW in-row CDU sized per row (`ceil(966 kW / 1800 kW) + 1`).
  RD110 has 9 CDUs per block.

## Rack elevation: GB300 NVL72 (C01)

![GB300 NVL72 rack elevation](rack-elevation-gb300-nvl72.png)

| U | Item | Lineup / busway |
|---|---|---|
| 48 | fibre patch panel | |
| 46, 45 | 2 × Spectrum SN2201 (OOB) | |
| 42, 41 | power shelves 1–2 (33 kW, 6 × 5.5 kW PSU) | A |
| 40, 39 | power shelves 3–4 | B |
| 37–28 | 10 compute trays | |
| 27–19 | 9 NVLink switch trays | |
| 18–11 | 8 compute trays | |
| 9, 8 | power shelves 5–6 | C |
| 7, 6 | power shelves 7–8 | D |
| 0U | 50 V DC busbar, 2 liquid manifolds | |

The shelf U positions come from dcforge's `rack_system` for this architecture: the MGX 48U NVL72 layout and the NVIDIA
DGX GB user guide order. The power train is 8 × 33 kW = 264 kW installed, or 132 kW usable at N+N (4 + 4 shelves).

## racks.json

`racks[]` lists each of the 192 AI racks with these fields:

- `id` (`H1-C18`), `hall`, `row`, `position`, `x_mm` and `y_mm` in the hall, `su`.
- `rack_group`: 1–6, the compute row, which is the RD110 group `RACKS-1-16` … `RACKS-81-96`.
- `busway_feeds[]`: A–D, each with dcforge busway id, RD110 busway, breaker and IT critical switchboard, 2 × 63 A
  feeds and the shelf U positions.
- `ups_lineup` (all of A–D), `max_kw` (142) and `idle_kw` (42.6).

`support_racks[]` lists dcforge's non-AI racks with their design and typical kW. `halls` and `site` hold the totals.

In the RD110 one-line, busway 4 in each group comes from lineup A, 3 from B, 1 from C and 2 from D.
