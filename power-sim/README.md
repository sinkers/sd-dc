# Power sim: composable electrical simulations

Drop-in electrical components (grid, BESS, UPS, GPU servers, a demand-response
controller) that wire together into simulations of a site's point of
connection. Each component is an IndustroML asset kind, so a simulation is an
IndustroML model with parameters attached, and the viewer draws it from that
model.

**Status: three simulations built, 203 tests.** `bess-dr`: grid, BESS and UPS with
price-driven demand response, grid disturbance ride-through and a standby
generator. `training-grid`: a synchronous GPU training job through rack power
shelves and a UPS to the grid, at 20 to 100 ms steps. `site-40mw`: a 40 MW
GB300 site (four RD110 blocks) for a year at recorded Tasmanian prices and
frequency. The bidirectional UPS replacing the BESS is still to come.

```bash
./serve.sh                       # viewer and API on http://127.0.0.1:8780/
cd model && python3 -m pytest -q tests

python3 -m dtpower scenarios bess-dr
python3 -m dtpower run bess-dr --scenario nsw-spike --set BESS-1.capacity_kwh=800
python3 -m dtpower model bess-dr # the IndustroML model, as JSON
python3 -m dtpower run training-grid --scenario lifecycle
python3 -m dtpower export training-grid --out viewer/data/training-grid   # static copy
python3 -m dtpower run site-40mw --scenario base
python3 tools/fetch_tas_data.py                   # rebuild the Tasmanian price and frequency data
```

The training simulation has its own page, `training.html`, and the 40 MW site
has `site.html`; both are linked from the main viewer's header.

The standard library only: no numpy, no websockets, nothing to install.

To publish it, `./deploy/deploy.sh` runs the tests, then rsyncs the model and
viewer to `/opt/dtpower` on the box that runs the air twin. It takes the host
from the environment (`REGION`, `NAME`, `DOMAIN`, `KEYNAME` or `KEYFILE`) or from
a private env file named by `DEPLOY_ENV`; it has no built-in default host. It
runs them as `dtpower.service` on `127.0.0.1:8780`, capped at half a core and 256
MB so it cannot crowd out the air twin, and adds the Caddy route
`sites.d/30-power.caddy`. The route is validated before Caddy reloads.

## Simulation 01: grid, BESS and UPS

```
UTIL ── MSB ──┬── BESS-1        DR-1 sets its power over a data link
              └── UPS-1 ── GPU-1
```

A GPU fleet behind a UPS, and a BESS beside the UPS on the same switchboard.
The controller charges the BESS when power is cheap and discharges it when power
is dear. The GPUs can also be power capped, either all the time or only while
the price is high. The viewer shows the day on a single-line diagram with
animated power flow, a card of dials and settings per asset, and trends for
price, power, state of charge and saving. Every slider re-runs the day (about
30 ms).

**What "$ saved" means.** The day is run three times: no BESS and no
price-triggered cap (the baseline), BESS only, and everything. The saving is

    baseline bill − bill − BESS wear ± change in stored energy

and it splits exactly into what the BESS earned and what the cap earned. The
stored-energy term values the difference between the battery's SoC at midnight
and at the start, at the day's median price. Without it, a strategy can look
good simply by ending the day emptier than it started.

### Scenarios

| Scenario | Price | Saving (defaults) |
|---|---|---|
| NSW1, 12 Oct 2026: $13,017 afternoon spike | AEMO, recorded | $1,724 |
| Same day with a 70 % GPU cap above $300 | AEMO, recorded | $1,763 (cap $39, costs 3.1 server-hours) |
| NSW1, 9 Oct 2026: morning and evening peaks | AEMO, recorded | $30 |
| NSW1, 10 Oct 2026: one $4,091 spike, perfect foresight | AEMO, recorded | $310 |
| SA1, 8 Oct 2026: negative prices all afternoon | AEMO, recorded | $15; the BESS is paid to charge, at −$84/MWh on average |
| Time-of-use tariff, evening peak | synthetic | $78 |
| Grid outage, 25 minutes at 18:00 | synthetic | UPS rides 17 min, then 18.5 kWh unserved |
| Flat $100/MWh | synthetic | negative: the control case |

### Grid disturbances

Seven scenarios run a 45-minute window at two-second steps around an event at
14:00. A sag is modelled as an event with a depth and a duration, not as a
sample, so a 150 ms dip inside a two-second step still counts as 150 ms.

| Scenario | What it shows |
|---|---|
| Sag to 70 % for 150 ms, UPS without ride-through | UPS on battery for 190 s, through a 3-minute resync, down to 83 %. Recharge at 20 % takes the UPS input to 194 kW, a new site peak |
| Same sag, UPS with ride-through | Inside the envelope (500 ms, down to 50 %), so nothing happens |
| Same sag, UPS max demand 160 kW | Recharge only gets the ~15 kW headroom above the load; UPS input never exceeds 160 kW |
| Same sag, BESS covers the recharge | BESS peak-shaves to 160 kW; the UPS recharges at full rate and the grid never sees it |
| Same sag, BESS without fault ride-through | BESS trips, waits 60 s, ramps back; the site goes over 160 kW until it catches up |
| Storm: four sags in seven minutes | Each sag restarts the resync, so ten minutes on battery and down to 47 % |
| Two-second interruption | No ride-through setting covers it; UPS to battery and BESS trips regardless |

The settings that compensate:

- **UPS:** ride-through on or off, plus input window, ride-through time and
  floor; resync time; walk-in time; recharge rate; max demand.
- **BESS:** fault ride-through (LVRT) on or off, with its envelope;
  reconnect delay; reconnect ramp.
- **DR controller:** hold the site to a max demand by discharging, whatever
  the price.

The BESS defaults (60 s reconnect, 16.67 % per minute ramp) are AS/NZS 4777.2
figures as commonly quoted, and the UPS ride-through envelope is typical rather
than any vendor's. All are `verified: false`.

### Generator

`GEN-1` lands on the main switchboard through its transfer switch. It's rated
in prime kVA with a power factor (250 kVA × 0.8 = 200 kW by default) and is
off unless a scenario turns it on. It starts on a grid outage, or on price
(at or above $500/MWh by default, with a 30-minute minimum run). After its
start delay (30 s by default) it either forms the bus on its own or runs in
parallel with the grid. Retransfer to the grid waits for the grid to be
healthy, then makes a 100 ms open-transition break. Islanded, it trips on
overload (110 %).

Fuel is costed into the bill at 0.27 L/kWh and $2/L, about $540/MWh, plus an
idle burn. The BESS dispatches before the generator, since stored energy is
cheaper. In parallel the generator always carries a 30 % minimum load.

| Scenario | What it shows |
|---|---|
| Grid outage, generator starts in 30 s | UPS on battery for 30 s, resync to the generator, recharge from it, then the retransfer break |
| Outage, UPS recharge trips the generator | 35 % recharge takes load to ~235 kW on a 200 kW set; it trips and the load drops |
| Outage, UPS max demand keeps the generator on | Same recharge held to 185 kW; the set stays inside its rating |
| NSW1 spike, generator above $500/MWh, no BESS | $1,567 saved after $172 of fuel. With the BESS on, the BESS covers the spike alone and the generator adds only fuel cost |

The flat-price case loses money (auxiliaries and no-load losses, nothing to
arbitrage). Read every other number against it.

Recorded prices are AEMO regional reference prices (public market data), at 30
minutes, in `model/dtpower/data/nem_prices.json` with a provenance block
(`verified: false`: whether an interval is labelled by its start or its end is not
yet confirmed, so a price could sit one interval early).

## Simulation: training run to grid

```
UTIL ── MSB ── UPS-1 ── PS-1 ── TRAIN-1
grid    board  UPS      rack power   training job
                        shelves      (GPU racks)
```

Data-parallel training steps every GPU in lock-step: all compute together, all
wait on the all-reduce together, all run the optimizer together. The racks do
not average each other out, so the whole fleet swings once per iteration and
drops together at every checkpoint, failure and job end. This simulation
follows that swing from the GPUs to the grid, at 20 to 100 ms steps, and
measures what three smoothing layers each take out of it:

| Layer | Where | What it does | What it costs |
|---|---|---|---|
| GPU floor and ramp limits | `TrainingJob` | GPUs burn power rather than fall below a floor; power may only rise and fall so fast | burned energy; throttled work on ramp-up |
| Shelf energy storage | `PowerShelf` | capacitors on the DC side cover fast edges; the AC input follows a filtered copy of the load | nothing measurable at this size |
| UPS input smoothing | `UPS` | the UPS limits how fast its input changes; its battery covers the gap and returns to a target charge | battery cycling; a recharge on top of the load after large drops |

The run is repeated with the layers switched on one at a time, in that order,
and every grid figure is reported for each: peak, trough, the largest swing in
any 5 s, the largest ramp in any 1 s, and the dominant oscillation with its
amplitude (DFT, 0.02 to 5 Hz).

Eight GB300 NVL72 racks (1,080 kW maximum) behind a 1,250 kW UPS, at defaults:

| Scenario | Grid swing in 5 s, kW: none / + GPU / + shelf / + UPS | Steepest 1 s ramp, kW/s | GPU burn, kWh |
|---|---|---|---|
| Steady training, 2 s iterations, no smoothing | 544 / 544 / 544 / 544 | 544 → 544 | 0 |
| Steady training, every layer on | 544 / 115 / 83 / 26 | 544 → 22 | 3.7 |
| Job lifecycle: start, checkpoints, failure, restart, end (15 min) | 714 / 714 / 714 / 123 | 714 → 25 | 30.5 |
| Failure mid-training, every layer on | 714 / 714 / 714 / 124 | 714 → 25 | 4.8 |
| Large model, 10 s iterations, shelf and UPS only | 544 / 544 / 544 / 124 | 544 → 25 | 0 |
| Racks 600 ms out of step, no smoothing | 389 | 389 | 0 |
| Sag during training, UPS without ride-through | 1,070 / 1,070 / 1,070 / 836 | 1,070 → 784 | 0 |

What the numbers say:

- **The GPU floor does most of the work on the iteration swing**, at a price:
  a 65 % floor burns about 10 % more energy over a steady run, and over the
  lifecycle run (checkpoints and a restart) 16 %.
- **The shelf capacitors are small.** NVIDIA rates GB300's at 65 J per GPU, about
  4.7 kJ per rack: enough to turn a step into an 80 ms ramp, not to carry a 2 s
  iteration. They round off edges; at 10 s iterations they do nothing at all.
- **The UPS is the only layer that holds a ramp rate** through job start,
  failure and restart, because only its battery is big enough. Its 2 %/s limit
  here is well inside the 0.5 to 20 %/s range of Schneider's Galaxy VXL
  "AI load smoothing" setting. That setting is made at the UPS display; the
  VXL's Modbus map exposes only an alarm bit for it.
- **Desynchronised racks are free smoothing.** A 600 ms spread cuts the swing by
  30 % with no hardware at all; perfect lock-step is the worst case.

### Training job calibration

The compute (93 % of rack maximum) and optimizer (60 %) levels come from our
own single-GPU B300 measurement: Llama-3.1 8B full fine-tune, bf16, where the
full step averaged 95 % of the 1100 W limit and the optimizer phase pulled
instantaneous power to about 59 %. A single GPU has no collectives, so the
communication level (45 %) and share (20 %) are estimates within the 20 to 75 %
of TDP published for the comm phase. An 8-GPU node measurement is the next
calibration step.

### Sources for the power shelf and GPU smoothing

Eight 33 kW shelves per rack, six 5.5 kW PSUs each, N+N (NVIDIA DGX GB200 user
guide; Vertiv; Flex; Lenovo LP2357). PSU efficiency above 96.5 % at 50 to 100 %
load, 97.5 % peak (vendor). GB300 storage: 65 J per GPU (NVIDIA technical
blog on GB300 power smoothing); Vertiv lists 150 J per PSU. GPU power floor up
to 90 % of TDP on GB200, 65 % used in a microbenchmark (arXiv 2508.14318).
GB300 rack 132 to 135 kW (HPE, Supermicro, Lenovo). None of these publishes
smoothing defaults, a capacitor voltage window or idle power.

## Simulation: 40 MW site, a year on the Tasmanian grid

`site-40mw` is top-down. The site is four Schneider Electric RD110 blocks: 192
GB300 NVL72 racks behind 48 Galaxy VXL 1 MW UPS
([`reference-sites/rd110-40mw`](../reference-sites/rd110-40mw/README.md)). It is
run at three timescales:

| Part | Step | What it answers |
|---|---|---|
| Year | 5 min, 365 days of TAS1 prices | what the site pays, and what each price response saves and costs |
| Frequency | 4 s, the 20 largest recorded Tasmanian excursions | what the UPS batteries could do as fast frequency response, and how much battery that uses |
| Swing | 20 to 100 ms, `training-grid` for one UPS cell × 48 | the training job's own swing at the grid connection |

The year model takes average training power from the `TrainingJob` component
(one iteration integrated exactly), so it shares physics with the sub-second
model. One UPS cell is 4 racks on one 1 MW UPS, which is the site's ratio of 192
racks to 48 UPS. Multiplying a cell is exact while the racks are in lock-step.

Price responses, each run against the same year and the same job interruptions:

| Response | How |
|---|---|
| Cap | GPU power cap (default 70 %) while the price is at or above a trigger ($300). Throughput is taken as linear in power above idle, which overstates the loss |
| Pause | racks idle while the price is at or above a trigger ($1,000) |
| Shave | Galaxy VXL peak shaving (Modbus registers 57380 to 57383): the UPS carries its load from battery down to a minimum charge (60 %), recharging below the trigger |
| Combined | all three |

Results for the `base` scenario, 19 Dec 2025 to 19 Dec 2026, at the default
settings:

| | |
|---|---|
| Grid draw while training | 31.0 MW (24.9 MW GPU racks at 91.3 % of maximum with the GPU floor, 1.5 MW support racks, losses, 10 % cooling) |
| Energy, cost | 260.6 GWh, $19.7 M at TAS1 spot ($75.6/MWh paid against a $75.5 time-weighted mean) |
| Pause above $1,000/MWh | saves $356 k over 29 intervals for 32,000 GPU-hours ($97 k at $3/GPU-h) |
| UPS peak shaving above $300/MWh | saves $220 k with no lost work, at 71 equivalent cycles of the usable battery |
| GPU cap above $300/MWh | saves $172 k but loses more GPU time than that is worth, on the conservative throughput rule |
| Training swing at the grid, lock-step | 13.6 MW in 5 s and 13.6 MW/s; 0.83 MW and 0.75 MW/s with every smoothing layer on |
| Failure and restart | 17.8 MW swing unsmoothed; the UPS layer holds the ramp to 0.96 MW/s |
| Tasmanian frequency | 9,259 minutes below 49.85 Hz, lowest 48.969 Hz. The deepest event needs 20 MW of UPS response for 2.7 % of the batteries' energy |

The frequency response is one-directional: a Galaxy VXL can carry its own load
from battery, so the most it can take off the grid is the site's IT load. It
cannot export.

Tasmanian frequency dips below 49.85 Hz on 349 of the 365 days. It falls below
49.5 Hz on 292 of them, for 8 to 20 s at a time. Those dips are real, not data
errors:

- 83 % of them fall within one dispatch interval of Basslink starting, stopping
  or reversing.
- The Frequency Operating Standard treats that as a load event, with a 48 to
  52 Hz band for Tasmania.
- AEMO's quarterly frequency monitoring reports give the same event minima.

A 49.85 Hz trigger would therefore cycle the UPS batteries almost every day;
the trigger setting is there to study that trade-off. AEMO flags the first
sample of a transient as bad. With those samples excluded, every event minimum
here is an upper bound.

Data: `model/dtpower/data/tas/`, rebuilt by `tools/fetch_tas_data.py` (AEMO
aggregated price and demand CSVs; Tasmanian 4-second frequency from AEMO's
Frequency Performance Payments data). Provenance is in `provenance.json`, and
the notes are in `docs/research/tas-price-frequency-data.md`.

## The viewer

The viewer has four tabs. The header, on every tab, names the scenario and
holds the playback controls, so playback continues whichever tab is open. The
URL tracks the tab (`#scenarios`, `#config`, `#sim`, `#reports`).

| Tab | What is on it |
|---|---|
| 1 Scenarios | Pick a preset, or build one on the scenario timeline |
| 2 Config | Every equipment setting, built from each component's schema |
| 3 Simulation | Supply status, the single-line diagram, live readouts per asset, and voltage, power and SoC trends. No money on this tab |
| 4 Reports | Price now and the BESS dispatch prices, the financial summary, price and saving trends, and the report with its exports |

Click equipment on the diagram to open its settings on Config. Click an event
in the report to jump to that moment on Simulation. Print works from any tab
and includes the diagram, the trends and the report.

## Live: the 40 MW site in real time

`live.html` runs one simulated site in real time, shared by everyone viewing
it: four RD110 blocks, 1,193 electrical assets from the IndustroML model, 192
GB300 NVL72 racks from the dcforge layout, and one training job across all
13,824 GPUs. Start it with `./serve.sh` (or `python -m dtpower serve`) and open
`/live.html`.

| Tab | What is on it |
|---|---|
| Site | Grid import, frequency, by-block totals, and where every kW goes (IT, shelves, cables, UPS, transformers, cooling) |
| Racks | The four halls as laid out, every rack coloured by its power; totals by hall and row |
| Rack | Inside one rack: 8 AC feeds, 8 power shelves, 18 compute and 9 switch trays, 72 GPUs with volts and amps each |
| SLD | IndustroML's drawings with live kW, A, V and % loading at each asset; click an asset to trace everything upstream and downstream, and on to the racks it feeds |
| All assets | Every asset's kW, kvar, V, A, % of rating, loss and state |

The controls on the left drive the job (start, checkpoint, fail a GPU, stop),
the grid (a voltage sag, a 110/11 kV transformer trip and restore, a recorded
Tasmanian frequency event replayed in real time) and the smoothing (GPU floor
and ramp limits, shelf energy storage, UPS input smoothing, UPS frequency
response). The URL tracks the tab and selection, so a link opens on a rack or
GPU.

How it works (`model/dtpower/live/`):

- `graph.py`: the site's electrical network, built by `tools/build_site_graph.py`
  from the IndustroML model and the dcforge rack layout
  (`data/site/rd110_40mw.json`). Normally open ties and generators are standby
  sources; A/B-fed plant shares its load between live sources.
- `electrical.py`: a backward/forward sweep each step. Backward sums P and Q up
  the tree with cable, busway and transformer losses; forward carries voltage
  down with cable and transformer drops. The 110/11 kV transformers have
  on-load tap changers; UPS outputs are regulated.
- `job.py`, `rack.py`: the training job's state machine and the part split
  inside a rack (GPU, CPU, NVLink switch, the rest), on a 50 V DC busbar.
- `runtime.py`: steps at 50 ms (about 15 ms of compute) using the same
  PowerShelf and UPS components as the other simulations.
- `api.py`: `GET /api/live/{topology,summary,assets,racks,rack/<id>,rollup/<level>,hall/<id>,history}`,
  `POST /api/live/{command,configure,reset}`, and `GET /api/live/stream`
  (server-sent events, the views chosen by query string).

The SLD sheets come from IndustroML's `--svg` output, copied in by
`tools/build_live_drawings.py`. Every number is modelled, not measured: the
stream is shaped so a site's real telemetry could replace the model asset by
asset.

### One hall in 3D, with the load on it

`hall.html?hall=H1` draws one hall at rack and tray level and puts the live
load on it, one layer per question:

| Layer | Shows | Comes from |
|---|---|---|
| Jobs | Each rack coloured by the workload it runs, brighter in a busier phase (compute, comm, optimizer, serving) | The live simulation |
| Power | Four busways per row (A to D), arrows moving with the current, colour by % of rating; tap-off drops by rack load; power shelves by load | The live simulation |
| Coolant | CDU supply and return headers to each pair of rows, a drop to every rack, coloured by temperature; CDU panels by load | `live/hall.py`: estimate |
| Network | Fibre trays from each row to the network racks, pulses by scale-out traffic; switch trays glow with NVLink traffic | `live/hall.py`: estimate |
| Air and heat | Fan walls turning with the heat they remove, contained hot aisles tinted by their heat, air flow | `live/hall.py`: estimate |

Click a rack for its job, power, coolant, traffic and 72 GPUs; **Open rack**
slides its trays out and shows each compute tray's four GPUs coloured by load.
The side panel lists what runs where on the site, with the job and serving
controls, and switches hall. **Tour** is a guided walk of about 80 seconds through the
layers; `?tour=1` starts it on load.

`GET /api/live/hall/<id>` (or `stream?hall=<id>`) returns the layers.
`live/hall.py` derives coolant, heat and traffic from the simulated rack power,
with every constant labelled: 85 % of rack heat to liquid, PG25 at 30 °C
supply and a 10 K rise at maximum heat (fixed flow per rack), CDUs assigned to
pairs of rows in order (the site model has no pipe data), and NVLink and
scale-out line rates loaded by phase (estimate). What the page shows about the
racks comes from the hall view's `spec`, built from the site profile's `rack`
block: name, GPUs, line rates (for RD110, NVIDIA's published 130 TB/s NVLink
per rack and 800 Gb/s per GPU) and the rack front's U positions; rack maximum
and busways come from the site graph. Positions all come from `model3d`, so
another site's hall, or another rack, draws the same way.

`?capture=1` stops the clock: a recorder calls `hallCapture.frame(dt)` and
`hallCapture.poll()` to render the tour frame by frame at any speed, for a
video.

## Scenario timeline and report

Every scenario, preset or not, appears on the **scenario timeline**. It has a
price day, a window, a step, and four lanes of injected events:

- voltage sags
- grid outages
- price spikes
- load changes

Drag an event type onto its lane, drag a placed event to move it, and select
it to set its time and details. The first edit turns the preset into a custom
scenario called "(edited)". Every change re-runs. Custom scenarios go to the
same `POST /api/sims/bess-dr/run` endpoint with `"scenario": "custom"` and the
timeline as `"custom"`. The server checks them: the window must fall within
the day, the step must be one of the allowed values, there is a limit of 6,000
steps and 50 events, and a rejection says why.

The **report** at the foot of the page has these parts:

- the results;
- the injected events;
- the settings that differ from default;
- the plant figures, from `dtpower/report.py`:
  - grid voltage: lowest, mean, sags and outages with their times;
  - power flows: peak, mean, lowest and energy for grid import, UPS input,
    output and losses, GPU load and its demand before any cap, BESS charge and
    discharge, and the generator;
  - state of charge: start, end, lowest (and when), and highest for the BESS
    and the UPS battery;
  - power capping on the load: each capped period with the load it was held
    to, the most cut, the lowest throughput and the mean price, or a line
    saying no cap applied;
- plant charts (voltage, power, SoC, GPU load against its demand before the
  cap, and compute throughput), so the printed or exported report carries the
  data, not only the tables;
- the sequence of events: every state change the model went through, with the
  SoC and kW at that moment. `dtpower/events.py` builds it from the run's
  snapshots, so any simulation built from these components gets one. Click a
  row to jump the playback there.

You can print the report or save it as a PDF, download it as a self-contained
HTML file, or download the events as CSV. A time-series CSV is also available:
every step's voltage, power flows, SoC, GPU load, demand before cap, cap
state, throughput, generator output, price and running saving.

## Components

Each one lives in `model/dtpower/components/` and knows nothing about any
simulation. It declares:

| | |
|---|---|
| `kind` | its IndustroML asset kind; `components.REGISTRY` maps kind to class |
| `role` | how the network steps it: `source`, `bus`, `conversion`, `storage`, `load`, `controller` |
| `ports` | its IndustroML interfaces (name, medium) |
| `schema` | its parameters: label, unit, range, default. The viewer builds its controls from this |
| `step(...)`, `snapshot()` | the physics, and what it reports each step |

| Component | Kind | Role | Model |
|---|---|---|---|
| `Grid` | `utility_supply` | source | capacity limit, spot price plus flat adder, optional export |
| `Busbar` | `switchboard` | bus | lossless node |
| `BESS` | `bess` (proposed) | storage | `Battery` behind a `Converter`, aux load, modes, grid-following: trips on outage |
| `UPS` | `ups` | conversion | load-dependent loss curve, eco mode, static bypass on overload, `Battery` ride-through, recharge, optional battery-assisted input smoothing |
| `TrainingJob` | `gpu_rack` (proposed) | load | synchronous training: per-iteration compute, comm and optimizer phases; init, checkpoints, failure and restart; GPU power floor, ramp limits and cap; racks spread across a desync |
| `PowerShelf` | `power_shelf` (proposed) | conversion | rack PSU shelves: fitted efficiency curve, optional capacitor energy storage with filtered, ramp-limited AC input |
| `GPUServerLoad` | `server` | load | fleet of DGX H100/B200/B300, GB200 NVL72, Vera Rubin NVL72 (Max-Q or Max-P), or generic; workload profiles; fixed or price-triggered power cap |
| `PriceController` | `plc` | controller | price thresholds, or an optimal perfect-foresight schedule |
| `Battery`, `Converter` | | parts | cells at the DC terminals; bidirectional PCS. Both are reused by BESS and UPS |
| `PriceSignal` | | input | recorded NEM day, time-of-use, or flat |

`Battery` and `Converter` are the parts the next simulation recombines: a UPS
whose rectifier is a bidirectional `Converter` can push its battery back onto the
bus, which is what would let it replace the BESS.

### The network

`dtpower/network.py` runs any radial IndustroML-shaped model: assets by kind,
cables from supply end to load end, a `data_link` from a controller to the
storage it drives. Parameters go in each asset's `attributes.simulation`. Each
step it walks the tree from the supply. Loads report demand, conversions turn
output into input, and at each bus the passive feeders are summed before the
storage's controller decides, so the controller knows what the site draws. The
grid takes the remainder. It rejects double feeds, unknown kinds and assets
with no supply.

**Telemetry.** `Network(..., measurements={asset_id: fn(t) -> dict})` hands an
asset its measured values through `observe()` instead of modelling it. It is
implemented for the GPU load (measured kW) and is the seam for running these
same components against a live site.

## IndustroML alignment

The kinds used are IndustroML's own (`utility_supply`, `switchboard`, `ups`,
`server`, `plc`), except **`bess`, `gpu_rack` and `power_shelf`, which
IndustroML does not have yet.** Nor
does it have `battery` or `inverter`. The BESS is marked `kind_proposed` and
flagged in the viewer and the API. Adding `bess` (and probably `battery_string`
and `inverter`) to `industroml.schema.json` is the change that would let these
models validate.

The model also leans on two things IndustroML only has as free-form
`attributes`: the simulation parameters, and the assumption that a cable's
`from` is the supply end. A typed ratings block (IndustroML's own known gap)
would let `UPS` read `power_kva` straight from a design model instead of its own
`rated_kw`.

## Where this goes

1. **Simulation 02:** UPS with a bidirectional inverter in place of the BESS.
   The same day, the same scenarios, and the question is whether a larger UPS
   battery doing double duty (ride-through and arbitrage) beats a separate BESS,
   and what reserve it must hold back for the outage case.
2. **Drag-and-drop composition.** The pieces are already model-driven: `GET
   /api/components` lists every kind with its role, ports and schema (the
   palette), the network accepts any radial model (the canvas), and the
   single-line diagram is laid out from the connections. What is missing is the
   editor, and the generalisation of the summary from asset ids to roles.
3. **Telemetry.** Extend `observe()` to the grid meter, BESS (SoC, kW) and UPS,
   and add a measurement source that reads the site historian.

## Assumptions to know about

All `verified: false`. These are the numbers to replace with measured or
datasheet values before quoting anything:

- **UPS loss curve.** About 96 % at full load and 94 to 95 % at quarter load in
  double conversion, 99 % in eco. The shape of published curves, not any one
  vendor's.
- **GPU power.** Idle is estimated for every model. DGX H100 and B200 maximums are NVIDIA datasheet figures. DGX B300 (14.5 kW) is from reseller listings. Vera Rubin NVL72 (190 kW Max-Q, 230 kW Max-P) comes from supply-chain estimates; NVIDIA has published no figure.
- **Throughput under a power cap.** (capped dynamic power / uncapped) ^ 0.35.
  A cap to 70 % of maximum keeps about 85 % of throughput. To calibrate.
- **Battery wear.** $25/MWh discharged. A round number in the range a pack
  cost spread over its lifetime throughput gives, not a figure from a quote.
- **Generator.** 0.27 L/kWh near full load, $2/L diesel, 10 % idle burn, 30 %
  minimum load in parallel, 110 % overload trip. Typical diesel figures, not
  any one set's.
- **BESS reconnect.** 60 s delay and 16.67 % per minute ramp, AS/NZS 4777.2 as
  commonly quoted; not checked against the standard.
- **Training job.** Communication level and share, idle (30 % of rack
  maximum), and the rack's compute level relative to the GPU's are estimates.
  Phases are square: no GPU-level transients faster than a step, no 5 to 30 Hz
  ripple inside the compute phase.
- **Power shelf.** Capacitor losses and the voltage window are not modelled;
  usable energy is taken as given. The 10 %-load efficiency point is ours.
- **UPS input smoothing.** Modelled on the documented Galaxy VXL setting
  (ramp-up and ramp-down 0.5 to 20 %/s, target charge 40 to 90 %); the control
  law is ours. Its overload behaviour (input capped at 123 %, battery to 150 %)
  is not modelled; this UPS goes to bypass on overload.
- **No demand charges, no reactive power, no cable losses.** Everything is kW
  at unity power factor, and the bill is energy only.
- **Optimal is near-optimal.** It plans at full power on a grid of SoC levels.
  Where the site holds discharge below full power, it can trail well-tuned
  thresholds by a few percent.
