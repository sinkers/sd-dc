# Construction layers for a data centre site

The standard order a site goes up in, as layers. Each layer lists what it
normally builds, what it waits for, and the temporary works worth modelling.
Use it to propose a plan; the project's own programme, contractor and vendors
override it. Durations are deliberately not given: they depend on the site,
the crew and the contract, and a plan takes them from a source or records them
as an allowance.

| # | Layer | Builds | Waits for | Temporary works |
|---|---|---|---|---|
| 0 | Site establishment and enabling | Compound, site fencing, gates, temporary power and water, demolition and removals | Possession, permits | Compound, laydown, gate openings, haul routes, no-go zones (overhead lines, easements), cranes for removals |
| 1 | Bulk earthworks | Clearance, cut and fill to formation, retaining | 0 | Stockpiles, sediment controls, haul routes |
| 2 | Below ground services and drainage | Stormwater pits and pipes, sewer, water, HV and LV ducts, earthing grid, fuel lines, comms pits | 1; on a refit, removals over the route | Open trenches, spoil, existing services to locate (survey), trench shoring |
| 3 | Roads and hardstand | Access road, crossovers, culverts, aprons, car park, crane pads | 2 under the road | Crane runway, temporary surfacing |
| 4 | Foundations, slabs and plinths | Building footings and slabs, equipment plinths and pads, substation slab, bunds | 2 (ducts cast in), 1 | Formwork, pour sequence, cure time before load or lift |
| 5 | Building structure and envelope | Frames, walls, roof, doors, louvres | 4 | Scaffold, MEWP zones, crane for steel |
| 6 | Modules craned in | Generators, transformers, switchgear, chillers, dry coolers, PTU or power modules, prefabricated plant rooms | 4 cured, 3 (crane pads and runway), access clear | Crane set-ups with outrigger pads, lift radii, exclusion zones, delivery route and turning space, no-go zones under lines |
| 7 | Plant and services inside the halls | Fan walls, CRAH, CDUs, pump skids, pipework, busway, boards, cable tray and cables, fire systems | 5 weather-tight, 6 for the plant they connect | Delivery route into the hall, door sizes, forklift lanes, floor loading |
| 8 | Energisation and commissioning | HV energisation, SAT, pre-functional tests, IST, black-building test | 6, 7 | Load banks and their positions, temporary generation |
| 9 | IT equipment delivery and installation | Racks, pods, rack PDUs, IT cabling | 7 (cooling and power to the pod), usually before IST | Loading dock, staging area, path from dock to pod |
| 10 | Operation and servicing access | Service clearance round each item, replacement routes, failed-module laydown, fuel tanker path | 9 | Shown as the final layer: zones and routes, not works |

## What to look for in the model

- **Works layers already drawn**: crane set-ups (outrigger rectangles), lift
  radii (circles named for the item and radius), hook lines, trench lines,
  laydown pads, removals. Use them as `temp` on the task that needs them.
- **Existing**: groups named EXISTING, survey, utility assets. On a refit they
  are `existing`; items marked for removal are `existing` and `removes`.
- **Plant units**: one `App::Part` per unit (GEN 1 UNIT, CH-1 UNIT) is the
  usual grain for a lift task.
- **Superseded and review groups**: exclude them, so they neither appear nor
  count as unassigned.

## Checks the compiler makes

- **support**: a part may not start before what it sits on is finished. Catches
  a lift scheduled before its plinth has cured, or pipework before its skid.
- **unassigned**: every solid is either built by a task, existing, or excluded.
- **empty-rule**: every rule in a task matches something in the model.
- **access**: each item's service clearance (from the plan's `service_access`)
  is free of other solids, ignoring what it stands on, what touches it (its own
  connections), what is removed, and anything the zone's `ignore` rules list.
  Bounding boxes, so treat a finding as "look here", not as a clash.

## Clearances

Service clearances come from each vendor's installation manual, and switchboard
working space from the electrical standard the project designs to. Record the
source beside each `service_access` entry; until confirmed it is an allowance.
