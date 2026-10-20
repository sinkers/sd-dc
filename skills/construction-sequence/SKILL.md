---
name: construction-sequence
description: Build a layered construction sequence for a data centre site from its FreeCAD model, and show it as a 4D view that plays the site going up date by date - site establishment, earthworks, trenching and drainage, roads, foundations and plinths, building structure and envelope, modules craned in, plant and services built inside the halls, IT equipment delivery, commissioning, and the servicing access left at the end. Use when someone wants a construction plan, build sequence, staging or 4D view of a site, asks how a site gets built or in what order, wants to see crane lifts, laydown, trenches or delivery routes over time, or wants to check that plant can be serviced and replaced once built. Works for a new build (ground_up) and for a refit of an existing site (refit).
---

# Construction sequence

A construction sequence answers three questions about a site model: in what
order does it get built, what temporary works does that need (cranes, laydown,
trenches, routes, no-go zones), and once it is finished, can every item be
reached, serviced and replaced. This skill writes the sequence as a plan file,
compiles it against the model with checks, and produces a 4D view that plays the
site going up, one layer at a time.

The output is three things:

1. `sequence.yaml`, the plan: layers of tasks, each with a duration, its
   predecessors, a source for the duration, and rules saying which model parts
   it builds, removes or uses temporarily.
2. `plan-<mode>.json` and `plan-<mode>.md`: the dated programme, the part to
   task map, and the checks.
3. A static 4D viewer (`index.html`, `app.js`, the model GLB, the overlays),
   served from one folder.

## Ground rules

1. **Project data never goes in this repository.** The repository is public.
   The plan, the model export and every output go in the project's folder or a
   private working folder outside the repo. Put
   `# PRIVATE: project data. Do not commit to a public repository.` at the top
   of every plan file.
2. **Never invent a duration.** Every task needs `days` and `source`. A
   duration from a programme cites the programme and task; one from a vendor
   cites the vendor; a planning allowance says `ALLOWANCE` and is listed as
   OPEN for the user to confirm. `sequence.py` refuses a task without either.
3. **Look before you ask.** Search the project folder for a programme (MS
   Project, Gantt exports), a lift plan, a logistics plan and vendor delivery
   data before asking. Propose what you find, with its source.
4. **Read the model's own structure.** Rules match FreeCAD group labels and
   part labels, so the plan follows the model. If the model already holds works
   layers (crane set-ups, lift radii, trench lines, laydown pads), use them as
   temporary works rather than drawing new ones.
5. **Existing is a state, not an omission.** On a refit, what already stands is
   `existing` and shown from day one; what is demolished is `removes`. The same
   plan can carry a `ground_up` variant (tasks marked `modes: [ground_up]`) for
   a whole-site build sequence.

## Workflow

### 1. Export the model

```bash
tools/build.sh PLAN.yaml --fcstd MODEL.FCStd --show "<hidden works group>" ...
```

The first two steps of `build.sh` export the model: solids through
`../../model-review` (GLB plus a part table with each part's tree path and
world bounding box) and 2D linework through `tools/extract_overlays.py`.
`--show` forces a group the saved view hides into both exports, typically the
works-sequence group and existing items that will be removed. Run it with a
minimal plan (site, start, model paths, one layer) to get the part table, then
write the real plan from what the model contains.

A linked component (an `App::Link`, such as a vendor's IT pod) exports as
one part. To deliver what is inside it piece by piece (racks, busway,
containment), add `--explode "^POD \d - "` (a regex on the link's label):
`tools/explode_links.py` writes `exploded.glb` and `exploded.parts.json`, whose
parts stand in for the links. List both tables in `model.parts` and both GLBs
in `model.glb`.

To see what is there:

```bash
python3 -c "import json,collections; m=json.load(open('out/model.parts.json'))['part_table'];
[print(v,k) for k,v in sorted(collections.Counter(' / '.join(p['path'][:3]) for p in m).items())]"
```

### 2. Write the plan

Start from `templates/sequence.template.yaml`. Use `references/layers.md` for
the standard layers, what each normally builds, typical dependencies and the
temporary works to look for. Then quiz the user, a round at a time, only for
what the model and documents do not answer:

| Round | Ask about |
|---|---|
| Programme | Start date, working days, holidays, any fixed dates (energisation, RFS) |
| Existing | What stands today, what is removed, what belongs to the utility or a neighbour |
| Site logistics | Gates and access, laydown, compound, haul and delivery routes, no-go zones (overhead lines, easements) |
| Lifting | Crane type, set-up positions, lift list (item, weight, radius), whether the model holds a lift plan |
| Packages | Who builds what and in what order: civil, structure, mechanical, electrical, IT |
| Deliveries | Module sizes and weights, long-lead dates, IT delivery windows |
| Servicing | Clearance per item from vendor manuals, replacement routes, failed-module laydown |

Rules (`builds`, `removes`, `temp`, `existing`, `exclude`, `context`):
- `{path: "Group label"}` matches any group on the part's tree path exactly;
  `{path: "^regex"}` matches by regex.
- `{label: "regex"}` searches the part's label; `{name: "Box042"}` is exact.
- Keys inside one rule are AND; a list of rules is OR.
- `existing`, `exclude` and `context` may be split by mode:
  `{all: [...], refit: [...], ground_up: [...]}`.

Cranes. A lifting task carries `crane: {model, setup, lifts}`; its set-up is
the outrigger linework in its `temp` rules, and the viewer animates each load
it builds or removes (truck in, hoist, slew, lower, truck out). Crane tasks
close together form one visit; mark a visit's mobilise and demobilise tasks
with `crane: {role: mobilise}` and `crane: {role: demobilise}` and the crane
drives in and out on them along `logistics.crane.route_in` and `lane_y`
(model mm). Mobilise for the lifts, not for the site: the compiler warns when
a crane would stand idle more than `max_idle_days` (default 5).

Indoor deliveries. A task with `delivery: {door, unit, order, aisles}` brings
what it builds off a truck and through a loading door on a forklift. The door
goes in `logistics.doors` with its solid, the truck's spot, the forklift's
path outside and its first point inside. `unit: item` carries each load (racks,
CDUs, fan walls) to its place, the furthest from the door first, or in
`builds` order with `order: listed`. With `aisles: [{y, via}]` it travels the
aisle nearest the load, then rolls square into its slot. An aisle's
`handoff_x` is where the forklift sets the load down and skates take it on at
its own width, for an inner door narrower than the forklift. `unit: pallet,
groups: [regex, ...]` brings one crate per group (service-run parts) to the
aisle in front of it, and the group goes up piece by piece. Anything that
connects to an item delivered later, such as whips into racks, belongs to a
task after that delivery: the `support` check catches it.

A door's `truck_facing` and `truck_in` say how the truck gets to its spot.
For example, it can back in off the road through a gate with its cab out in
the gateway. The truck is checked all the way in, against what stands and
against fence lines outside a gate. `logistics.hardstand` names the surfaces
the forklift must keep to outside, built by the day. Export a slab's real
outline with `build.sh --footprint REGEX`, because a slab's bounding box
covers most of the site. The `support` check uses the same outlines. Where
the forklift must cross ground that is not hardstand (a verge between the
truck and a gate), a door's `off_hardstand: <reason>` turns that error into a
warning carrying the reason. A door's `note` is the message the viewer shows
while the door is in use. Gate rules match a gate drawn as a solid as well as
one drawn as linework; the gate's leaf is not counted as standing in the way.

Weather. `weather: dry` marks a task that goes ahead on dry days only, such
as racks carried across the yard from the truck. The programme table flags
it, and the viewer draws its open-air leg in blue dashes with a label and
marks its dates over the timeline. `wet_days: N` says how many of its `days`
are an allowance for rain. Until one is set, the `weather` check warns: take
N from the site's rain days for the month the task falls in.

Operational spacing. Each `service_access` rule names the requirement rows
it answers to (`basis: [R-001, ...]`). The rows come from the project's
spacing register, copied under `requirements: {source: {doc, rev, date,
url}, rows: {R-001: {text, value, treatment, basis, min_m}}}`. `min_m` is
the least clearance a row allows. Clicking an item in the viewer shows its
rule, what stands in its clearance, and the cited rows, linked to the
register.

The viewer writes no text over the model. Messages about what is happening
(the crane's lift, fence sections down, a truck backing in, dry days only)
show in the bar at the bottom, and the first view fits the whole site in the
space the panels leave clear.

Buried services. `lay: {order: downstream_first}` on a task lays a gravity
drain from its outfall upstream: the deepest invert first, each pit just
before the first pipe that meets it. `lay: {order: name}` lays run by run.
The viewer shows each piece going into its open trench (`trench_m` working
width, default 0.6 m), backfills behind it when the task ends, and makes the
ground see-through while it happens.

Dependencies are quoted strings: `"C1"` (finish to start), `"C1+5"` (five
clear working days after), `"C1:SS+3"` (three days after C1 starts), and
`"B3?"` (only if B3 is in this mode).

### 3. Compile and check (the gate)

```bash
tools/build.sh sequence.yaml --skip-export --check     # every mode, checks only
```

The checks run before any view is made. `build.sh` compiles every mode, prints
every finding and stops without writing the view if any check is an error
(`--strict` stops on warnings too). Never publish or hand over a view that has
not passed. Clear every error and review every warning with the user:

| Check | Means |
|---|---|
| `support` (error) | A part starts before the part it sits on is finished: a lift before its plinth has cured, pipework before its skid |
| `unassigned` | A solid no task builds and that is not existing or excluded |
| `empty-rule` | A task's rules match nothing: usually a label that changed in the model |
| `access` | Something stands in an item's service clearance once built (bounding boxes, so a screen, not a clash detection) |
| `crane-plan` (error) | A crane lift with no set-up (no outrigger linework, no `crane: {at}`), or one that lifts nothing |
| `crane-carrier` (error) | The crane's body at a set-up stands over something already built or existing |
| `crane-setup` (error) | An outrigger pad lands on something, something taller than the beams stands inside the spread, or the spread crosses a fence line |
| `crane-route` (error) | Driving in, between set-ups or out, the crane passes through something standing, or crosses a fence line outside a gate |
| `truck-park` (error) | The delivery truck's spot on the lane is blocked or crosses a fence |
| `crane-idle` (error) | A crane mobilised long before its first lift, or standing between lifts: split it into visits |
| `delivery-plan` (error) | A delivery names a door the plan does not define or the model does not have, or uses it before it is built |
| `delivery-door` (error) | A load, narrow side first, is wider or taller than the door it comes through (with the forklift's lift) |
| `delivery-route` (error) | Truck to door to place, the load meets something standing on the day, including loads this task has already placed |
| `delivery-truck` (error) | The delivery truck's spot is blocked or crosses a fence |
| `delivery-surface` (error) | Truck to door, the forklift (its width either side of its line) leaves the hardstand, or drives on hardstand not yet built |
| `delivery-crane` (error) | A delivery runs on a crane lift day, and its truck, the truck's way in, or the forklift meets the crane's outrigger spread or its module truck |
| `delivery-clash` | The model puts a load where something already stands (a rack overlapping a column): fix the model, not the route |
| `requirement` | A service clearance cites a requirement the plan does not hold (error), is smaller than a cited row's `min_m`, or cites none |
| `weather` | A dry-days-only task with no wet-day allowance in its duration |
| `crane-nogo` (error) | The crane's footprint enters a drawn exclusion zone, or comes nearer an overhead line than the plan's `clearance_m`; with no clearance set, the nearest approach is a warning to confirm with the network operator |

Fence sections can be taken down for the crane: `logistics.openings` names a
box, the task that takes it down and the task that reinstates it, and the
crane may cross fence lines inside it only while it is down. Moving a crane to
make room often moves it towards something else, such as an overhead line, so
re-run the gate after every change.

The crane checks need `logistics.crane` (carrier and outrigger sizes, route,
lane) and `logistics.barriers` / `logistics.gates` (fence linework and its
openings). They are judged against what stands on the day of each move or
lift, and the viewer animates the set-ups the checks passed.

### 4. Build and review the 4D view

```bash
tools/build.sh sequence.yaml --skip-export
python3 -m http.server -d out 8790      # http://127.0.0.1:8790/?mode=refit
```

Step through it with the user. Play runs six days a second and slows to half a
day a second during crane lifts and a day and a half during deliveries,
when the roof goes see-through and a forklift (one per delivery under way)
carries each load in from its truck. Check the order reads right at each layer
change, lifted items come in from above, temporary works appear only while
their task runs, and the final layer shows every service zone.

### 5. Hand over

Give the user: the programme table (`plan-<mode>.md`), the list of OPEN
allowances, the checks, and the viewer. The viewer is static, so it can be
published behind the organisation's sign-in; never on an unguessable URL
for a confidential site.

## Files

| File | Does |
|---|---|
| `tools/build.sh` | Model and plan to the viewer folder |
| `tools/extract_overlays.py` | FreeCAD 2D linework to `overlays.json` (freecadcmd) |
| `tools/sequence.py` | Plan to dated programme, part map and checks |
| `tools/crane.py` | The crane and truck logistics checks |
| `tools/delivery.py` | The indoor delivery checks: door, truck, forklift route |
| `tools/explode_links.py` | Linked components part by part (freecadcmd) |
| `tools/viewer/` | The 4D viewer (three.js, from a pinned CDN version) |
| `templates/sequence.template.yaml` | A blank plan |
| `references/layers.md` | The standard layers, their contents, dependencies and temporary works |
| `tests/test_sequence.py` | The compiler, on an invented site |
| `tests/test_delivery.py` | The delivery checks, on an invented hall |

Requires FreeCAD 1.x (`freecadcmd`), PyYAML, and `model-review` beside the
skill (`MODEL_REVIEW=` to point elsewhere).
