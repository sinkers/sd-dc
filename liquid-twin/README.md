# Liquid twin — two-loop DLC cooling

A real-time model of a data hall's liquid side: DLC cold plates → CDU → dry coolers.
Companion to [`../digital-twin/`](../digital-twin/), which does the air side of
the same hall and which this deliberately does not touch.

**Status: Phases 0–1, plus steady heat exchangers and the chiller plant, and
the Phase 4 review viewer.** The hydraulic network solve, ε-NTU plate exchangers
(`hx.py`), the free-cooling chiller plant (`chiller.py`) and the circuit and
scenario runs on the routed layout (`plant.py`) are built and tested. Transient
thermal transport (Phase 2) and controls are not. Temperatures come from Schneider
RD110 rev 3; see below for what it settles and what it changes.
[SPEC.md](SPEC.md) is the design; this README is what exists.

```bash
pip install -e '.[dev]'
python3 -m pytest loop/tests -q      # 137 tests
```

## Why this is not CFD

Reducing each heat exchanger to a couple of numbers leaves no flow field to
resolve. What remains is a 1-D hydraulic network plus 1-D thermal transport — a
few hundred states, solved in milliseconds. OpenFOAM keeps one optional offline
role: if manifold maldistribution is ever in question, a steady run of the
header yields per-branch loss coefficients that become constants here. Same
CFD → reduced-model contract the air twin already uses.

## The one decision everything rests on

**Flow is an output, never an input.**

The air-side CFD prescribes it — it puts a fixed mass flow on the fan wall
patches. That is right for a steady design-point study and useless
for asking what a closed valve does, because a prescribed flow cannot
redistribute. So every flow here is solved for:

| Element | Relation |
|---|---|
| Pipe, fittings | Darcy–Weisbach, friction factor from the current flow and temperature |
| Valve | `K = 1.296e9 / (Kv(x)² ρ)`, Kv from the characteristic at lift x |
| Pump | quadratic head curve, affinity-scaled for speed |
| Heat exchanger side | one loss coefficient from the rated pressure drop |
| Node | `Σ ṁ_in = Σ ṁ_out` |

Shut one of four identical rack branches and, with nothing else told to change:

```
all open     total 22.777 kg/s    5.694 each
rack1 shut   total 17.369 kg/s    0.007 / 5.787 / 5.787 / 5.787
```

Total falls 23.7 %, not the 25 % that was removed, because the pump rides up its
curve — and the three survivors each gain 1.6 %. Nobody modelled that. It falls
out of solving the network, and it is the reason the solver is built this way.

## What is here

```
liquid-twin/
├── SPEC.md              the design, all six phases
├── loop/dtloop/
│   ├── loop_params.json every number, with source and confidence  (Phase 0)
│   ├── params.py        the loader that refuses to invent one
│   ├── fluid.py         PG25 properties
│   ├── components.py    pipe, valve, pump, resistance
│   ├── network.py       nodes, branches, incidence
│   ├── hydraulics.py    the Newton solve                          (Phase 1)
│   ├── hx.py            ε-NTU plate heat exchangers, steady
│   ├── chiller.py       free-cooling chiller and plant
│   ├── layout.py        the routed loop, pipe sizing by velocity
│   └── plant.py         circuits on the layout, pump sizing, scenarios
└── loop/tests/          137 tests
```

## Phase 0: what is not known yet

`loop_params.json` holds every number the model uses together with where it came
from and how much to trust it. Eighteen are still null, and `params.py`
**raises rather than substituting a default** when one is asked for:

```
>>> LoopParams.load().get("temperatures.drycooler_approach_k")
PendingReference: temperatures.drycooler_approach_k is not yet known -
  pending a dry cooler selection at an Australian design ambient
```

A default would be a number nobody chose, indistinguishable downstream from one
somebody did. RD110 has since closed six of the original 24, including all four
loop temperatures; eighteen remain.

### The temperatures, from RD110

Schneider **RD110 rev 3**, the 10 MW GB300 reference design, settles the loop
temperatures. Both loops run a 10 K rise and the whole stack is 13 K wide:

| | value | grade |
|---|---|---|
| Facility supply / return (CDU CW) | **37 / 47 °C** | H, stated |
| TCS supply / return (cold plate) | **40 / 50 °C** | H, stated |
| CDU approach | **3 K** | M, derived: 40 − 37 |
| ASHRAE liquid class | **W40** | M, derived |

### But RD110 does not use dry coolers

Its baseline heat rejection is four **Uniflair XRAF4242A EHT high-temperature
chillers**, N+1. Dry coolers appear only in its Design Options list — *"integrate
dry coolers with adiabatic assist to further optimize energy electricity"* — with
no approach temperature given. A chiller makes 37 °C water at any ambient in
range; a dry cooler cannot make water colder than the air, so holding 37 °C
constrains ambient to `37 − approach`: 32 °C at a 5 K approach, 34 °C at 3 K.
Australian design dry bulbs are above that band, and so is RD110's own stated
maximum of 39.3 °C — which is consistent with its choosing chillers.

So for a dry-cooler architecture, **adiabatic assist is the enabling component,
not an optimisation**, and the number to chase is the site's *coincident wet
bulb*, not its dry bulb. SPEC.md §7.1 has the arithmetic. This makes `hot_day`
the primary scenario rather than a stress case.

### Two open items

- **The air/liquid split, still.** RD110 sharpened it rather than closing it: it
  states 87 % liquid / 13 % air, but for a 142 kW GB300 NVL72, where the example
  site's 60 kW liquid + 32 kW air imply 65 % for B300 nodes. Different machines, and
  a 22-point gap is about a factor of three on the air load. RD110's plant is
  recorded under `plant.rd110` so the two can be compared without merging.
- **Cold plate maximum inlet.** RD110's 40 °C is the design value, not the
  allowable limit. The margin between them is what every hot-day verdict is
  judged against, and RD110 does not state it.

## Phase 1: the hydraulic core

Newton on the branch flows and node pressures together, `J = [[-D, -A], [Aᵀ, 0]]`,
solved dense. Measured worst case — a valve toggling fully open and shut every
frame:

| branches | iterations | per frame | headroom at 10 Hz |
|---|---|---|---|
| 7 | 7 | 1.2 ms | 81× |
| 27 | 6 | 4.4 ms | 22× |
| 99 | 6 | 16.7 ms | 6× |

The cost is the Python loop over branches, not the linear algebra; vectorising
it is the first optimisation if the network grows.

### Three things the physics forced

Each of these was found by a test failing, and each is documented where it lives:

1. **A shut valve is a large finite resistance, never infinite and never a
   removed branch.** Infinite gives a singular Jacobian; removing the branch
   would discard the thermal states whose temperature rise is the thing the
   scenario exists to show. At `K = 1e10`, a shut valve passes 0.03 % of its
   open flow.

2. **The pump curve is clipped monotonic.** A quadratic through three ordinary
   datasheet points — (0, 50), (100, 45), (200, 25) — peaks at 16.7 m³/h, half a
   metre above shutoff. A network solve is only well posed when every branch's
   pressure is monotonic in its flow, and that half-metre is enough to put the
   iteration into a clean two-point limit cycle. Head is clipped flat over the
   rising stretch, and the reverse-flow region is a steep line rather than the
   quadratic, which otherwise supplies a second, entirely spurious root at large
   negative flow. The solver found that root before the clip existed.

3. **The Newton step is globalised by backtracking, not by a step clamp.** A
   fixed clamp caps how far an iteration travels without asking whether
   travelling there helped, and it was what produced the limit cycle above.

### And one result that contradicts the intuition

Cold PG25 is five times as viscous as hot, and it does cost more pressure in the
pipework — about 7 % between 40 °C and 5 °C. But **total loop flow barely moves**,
under 1 % across 5–45 °C, because the cold plates are modelled as fixed loss
coefficients that do not know the temperature, and denser cold fluid turns the
same pump head in metres into more pascals, pushing the other way.

So a system-level flow change is not a good check that viscosity is wired up.
`test_cold_fluid_costs_more_pressure_in_the_pipework` is; the cancellation is
pinned by its own test so that Phase 2 notices if it changes.

## The review model

```bash
./viewer/serve.sh                 # http://127.0.0.1:8770/
./geometry/run.sh                 # rebuild models/RD110_Loop.step (needs FreeCAD)
./viewer/prepare_geometry.py      # rebuild the browser bundle (no FreeCAD)
./deploy/deploy.sh                # publish to /loop/ on the air twin's box
```

RD110's plant as geometry: 4 chillers, 9 CDUs, 48 liquid-cooled racks, 148 pipe
runs over 598 m, and one control valve per rack — RD110_3.2's PCV01..PCV48.
Click any part to identify it; drag to orbit; `f` refits the view.

![the review model](docs/viewer-hydraulics.png)

Topology comes from `dtloop/layout.py`, which holds coordinates and connectivity
and imports neither FreeCAD nor numpy. Three things read it: the FreeCAD script
that exports STEP, the packer that builds the browser bundle, and — from Phase 2
— the hydraulic solver. That is §9 of the spec made real: a layout change moves
the physics and the picture together, because there is only one of them.

### Flow rates and pressure

The Phase 1 solver now runs on the actual layout, which is what having one
source for geometry and physics was for. Four independent circuits — the
facility loop and one TCS loop per pod, because they meet only across the CDU
plates:

| circuit | flow | design | pressure | peak velocity |
|---|---|---|---|---|
| facility | 152.7 kg/s | 152.3 | 205–434 kPa | 2.83 m/s |
| pod 1–3 | 50.6 kg/s each | 50.7 | 246–474 kPa | 2.82 m/s |

**18 CDU flow meters** (FM-F01..09 facility side, FM-T01..09 secondary) at
~60 m³/h each, and **4 chilled water pumps** in parallel between a common
suction manifold and a common discharge manifold, reporting suction, discharge,
head and shaft power. The manifold arrangement is not cosmetic: in series each
pump sees only its own chiller and the flows differ, while on manifolds every
pump sees the same differential, so identical pumps share equally and losing one
leaves the survivors to split the whole duty — 190 m³/h each instead of 180, and
30 % less facility flow overall. Click any
pipe for its flow, velocity and Δp; any rack for its duty and temperature rise.

Pipes recolour by flow, velocity or pressure drop, scaled per service — a DN40
rack drop and a DN300 main differ by an order of magnitude, and one global scale
paints every drop the same colour and says nothing.

**The pumps are derived, not guessed.** RD110 lists its chilled water pumps as
"to be sized upon design implementation", so `size_pumps` solves the circuit
once with the pumps as pure resistances, reads the head the system actually
needs at design flow, and fits a curve through it. Change a pipe size and the
pump follows.

### Electrical load → heat → liquid

Every watt into a rack leaves as heat; the 87/13 split is not an efficiency, it
is a routing question — which coolant carries it out.

| | |
|---|---|
| IT electrical | 7,536 kW (6,816 AI + 720 networking) |
| → liquid | 5,930 kW (78.7 % of IT) |
| → air | 1,606 kW |
| Carried by liquid | 5,930 kW |
| + pump work in fluid | 68 kW |
| **= rejected at chillers** | **5,998 kW** |

That last line matters: the pumps put their shaft power into the fluid, so a
plant sized on the IT load alone is short by the pumping.

And because flow is an output, each rack's temperature rise is whatever its
*solved* flow forces — `ΔT = Q/(ṁ·cp)`:

| scenario | verdict | worst rack |
|---|---|---|
| Design | PASS | 10.0 K rise, 50.0 °C out |
| One rack valve shut | **FAIL** | P1A01 starved |
| One rack valve at 50 % lift | **FAIL** | 28 % flow → 35.4 K → 75.4 °C |
| One CDU tripped | PASS | 12.4 K → 52.4 °C |
| One CWP tripped | PASS | pumps unbalanced by 59 kg/s |
| Pumps at 80 % speed | PASS | 12.5 K, and 34 % of the pump power |

Half lift on an equal-percentage valve is not half flow — it is 28 %, and it
cooks the rack. That is the characteristic doing exactly what it is for.

### Free cooling, and when the compressors start

The chillers are **Uniflair XRAF4242A EHT free-cooling** units. Below a crossover
ambient they are dry coolers — fans only, compressors off — and above it the
compressors make up whatever the coil cannot take. The ambient slider shows the
switch, and the chillers change colour with it:

| ambient | mode | fans | compressors | total | COP |
|---|---|---|---|---|---|
| 10 °C | free | 218 kW | 0 | **218 kW** | 27.2 |
| 25 °C | mixed | 218 kW | 143 kW | 361 kW | 16.4 |
| 42 °C | mixed | 218 kW | 1,157 kW | **1,375 kW** | 4.3 |

A factor of 6.3 in plant power across the range, and the crossover at RD110's
5,930 kW liquid load is **21.3 °C**.

This also corrects the framing in the first pass at SPEC.md §7.1. The arithmetic
there — "a dry cooler cannot make water colder than the air, so holding 37 °C
constrains ambient" — is not an argument against dry coolers. It is the
free-cooling mode boundary of the chillers RD110 already specifies. Nothing is
ruled out; what changes is the electricity bill.

`UA`, fan power and the COP curve are **grade L judgement**, not RD110 figures —
RD110 gives capacity at two reference climates and nothing about part load. The
shape is right and the constants are placeholders; `dtloop/chiller.py` says so.

### One arithmetic correction worth carrying

The liquid load is **87 % of the AI racks**, not of RD110's whole IT figure:
48 × 142 kW × 0.87 = 5,930 kW. The 48 networking racks at 15 kW are air-cooled,
so applying 87 % to all 7,536 kW gives 6,556 kW — which would *exceed* N+1
capacity (6,225 kW at RD110's Paris rating) and start a capacity argument that
the correct sum does not support. A test pins it.

### What showing the flow caught

Two bugs and a sizing error, all found by making the numbers visible:

1. **8.5 m/s in the facility mains.** RD110_3.2's only DN callout is DN150, and
   I had applied it to the mains as well as the branches — 540 m³/h through
   DN150. Four times the design velocity that was sitting unused in
   `loop_params.json` the whole time. Sizing on velocity gives DN300 for the
   mains (RD110's DN150 is right for the branches, at 2.8 m/s), and dropped the
   facility pump from 42.9 m of head and 30 kW to **23.0 m and 16.8 kW** — a
   44 % cut in facility pumping power. A test now guards the velocity limit.

2. **A tripped CDU backflowed.** With its pump stopped and no non-return valve,
   the solver drove flow *backwards* through the dead plate — FM-T01 read
   −62 m³/h — and the pod's apparent total went *up*, because two working CDUs
   were short-circuiting through the third. A correct solution of the network as
   drawn, and a nonsense as a plant. `CheckValve` exists because of it.

3. **Losing a pump appeared to increase flow.** Reporting circuit total as one
   pump's flow times their count is right only while every pump is doing the
   same thing — and the scenarios that matter are exactly the ones where they
   are not. With CWP-3 off, the survivors ride up their curves and the shortcut
   read 193 kg/s against a 152 kg/s design.

A fourth, less a bug than a lie: a starved rack reported ΔT = 6,820 K.
Arithmetically correct, because `Q/(ṁ·cp)` diverges as flow goes to zero, and
useless — there *is* no steady state, the rack is heating up. It now reports
"starved" and leaves the transient to Phase 2.

### What the geometry is not

Every run is a straight leg or a single right angle. Real routing turns far more
often, and each extra elbow is fitting loss the solver would see, so the fitting
counts here are a **floor, not an estimate**. `piping/route_engine.py` is where
A* routing, real bend radii and clash checking live; this layout is for reviewing
connectivity and equipment placement. A test pins the limitation so that routing
it properly is a deliberate act.

## Deployment

Published at `/loop/` on the air twin's host, sharing a host and a certificate
with the air twin at `/`. The host is not in this repo: `deploy/deploy.sh` takes
`REGION`, `NAME`, `DOMAIN` and `KEYNAME`/`KEYFILE` from the environment or from a
private env file named by `DEPLOY_ENV`. Nothing else is shared: the viewer is
entirely static — HTML, one JS module, a 0.6 MB geometry bundle and a manifest
carrying the solved hydraulics — so there is no service, no port and no Python
on the server. `deploy/deploy.sh` is an rsync and a Caddy route.

Two things it does deliberately:

- **A drop-in route directory rather than a shared Caddyfile.** Each component
  writes `/etc/caddy/sites.d/<name>.caddy` and reloads; nothing has to edit the
  file the other one owns, so two deploy scripts cannot overwrite each other's
  routes. `digital-twin/deploy/provision.sh` writes the `import` line on a new
  box, and this deploy adds it idempotently to an existing one — because
  re-provisioning to add one line of config would restart the air twin and drop
  its sessions.
- **Validate before reload.** That Caddyfile also serves the air twin, so a bad
  route file would take it down. The remote step runs `caddy validate` and
  removes its own snippet if it fails, then reloads rather than restarts, so
  live WebSockets are not dropped. The air twin's uptime counter is unchanged
  across this deploy, which is the check that it worked.

The one non-obvious detail is the redirect: every URL in the page is relative,
so `/loop` without the trailing slash resolves them against `/` and fetches the
air twin's index instead of the bundle. `redir /loop /loop/` fixes it.

## Next

Phase 2 is thermal transport — pipes discretised into finite volumes so a load
step sends a visible thermal front down the run, plus one ε-NTU component
serving as both CDU and dry cooler. It needs the RD110 temperatures to say
anything meaningful, but not to be built.
