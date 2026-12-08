# dcforge workflows: three entry approaches and how they link

Status: plan, 8 Dec 2026. Approach 1 is built. Approaches 2 and 3, the sketch MCP tools and the job queue are
**not implemented**: the home page shows them as mockups. This file is the contract they will be built against.

## 1. Summary {#summary}

A design can start from any of three places, and each one's output is another one's input:

| | Start from | You give | You get | Status |
|---|---|---|---|---|
| 1 | the cluster | architecture, GPU platform, server, size, hall/power/management options | rack layout (`sd-dc/rack-layout@0.2`), BOM, cables, power, thermal checks, management stack | built |
| 2 | the whitespace | a hall envelope and the cluster types it must accept | row blocks, rack positions, capacity per row, one cluster request per block | mockup |
| 3 | the site | nominal MW, compute mix, halls, amenities, space strategy, shell construction | block plan, site brief (`sd-dc/brief@1`), hall envelopes, queued heavy jobs | mockup |

```
            site brief (sd-dc/brief@1)                 hall envelope                      cluster request
  (3) SITE ─────────────────────────────▶ (2) WHITESPACE ──────────────────▶ (1) CLUSTER ─────────────▶ layout@0.2
     ▲  yard plant, cooling, power tools        │  row blocks, rack grid             │  racks, kW, rows
     │                                          ▼                                    ▼
     └──── required MW and plant ◀──── required whitespace ◀──── racks, row lengths, kW (reverse path)
```

Both directions matter. Top-down: a site's MW becomes halls, halls become row blocks, a block becomes a cluster.
Bottom-up: a chosen cluster says how much whitespace it needs (racks, row lengths, kW, cooling), and that says how
much site (MW, plant, yard) it needs.

## 2. Approach 1: start from the cluster {#cluster}

Built. The builder (`tools/viewer/static/builder.html`) runs `refarch.core.generate(request, catalogue)` in the
browser (Pyodide); the same function runs in the CLI (`tools/refarch.py`) and the service (`service/`). Output is
the layout JSON described in TOOLKIT.md section 4, with provenance on every figure.

Links out:
- **To approach 2**: the layout's `hall` block (rows, row lengths, aisle widths, containment, kW per row) is the
  whitespace this cluster needs. A future `whitespace_need(layout)` returns it as a hall requirement.
- **To approach 3**: total IT kW, facility kW and cooling loops roll up into the `it`, `power` and `cooling`
  blocks of a site brief.
- **Software**: the management stack is planned (TOOLKIT.md section 11.1); the cluster stack (Slurm,
  Kubernetes, Run:ai) is not defined yet.

## 3. Saved configs {#configs}

A **config** is a named request plus the tool it belongs to: `{id, title, kind, request, created, updated}`, with
`kind` one of `cluster` (built), `whitespace`, `site` (reserved). Two stores, shown as one list on the home page:

| Store | Where | When |
|---|---|---|
| this browser | `localStorage['dcforge-configs']` (`tools/viewer/static/configs.js`) | always; works on the static site and a file share |
| account | the service's saved layouts (`GET/POST/PUT/DELETE /api/layouts`, TOOLKIT.md section 13) | signed in with Google |

The builder saves and opens both (`builder.html#cfg=<id>`, `builder.html#layout=<id>`, `builder.html#new`).
Whitespace and site configs will use the same list with their own `kind`; the service will need a `kind` column
(or a separate table) before it stores them.

## 4. Approach 2: start from the whitespace {#whitespace}

Not implemented (mockup on the home page).

Inputs (`sd-dc/whitespace-request@0.1`, sketch):

```yaml
schema: sd-dc/whitespace-request@0.1
hall: {length_m: 48, width_m: 20, clear_height_m: 6, columns: [], doors: [], floor: {rating_kg_m2: 1200}}
envelope: {it_kw: 6000, liquid_share: 0.7, max_rack_kw: 140, cooling: [air, liquid]}
layout: {containment: hac, max_row_length_m: 24, cold_aisle_mm: 1200, hot_aisle_mm: 1200}
accept:                       # cluster types the hall must take: architecture ids from the catalogue
  - {arch: nvidia-dgx-superpod-b300-xdr, min_sus: 1}
  - {arch: nvidia-enterprise-ra-hgx-b300}
from_site: null               # or {brief: <id>, hall: <name>} when the envelope comes from approach 3
```

Output: row blocks (each a rectangle of rows with its cooling type and kW), rack positions, capacity per row and
block, which accepted cluster types fit and how many SUs, and one cluster request per block (opens in approach 1).
Reuses what approach 1 already has: row splitting and maximum row length, aisle widths, containment, floor checks
(the generator's hall planning step, `plan_hall` in `tools/refarch/core.py`, and the floor checks).

## 5. Approach 3: start from the site (master plan) {#site}

Not implemented (mockup on the home page).

Inputs: nominal IT MW and phases, rough compute mix (liquid-cooled AI, air-cooled), hall size and count,
amenities (offices, NOC/security, loading dock, storage/staging, workshop, end-of-trip and kitchen, parking,
plant yards, substation, generator yard, water storage), a **space strategy** and a **hall shell construction**.

Space strategy, from most compact to most spread out:

| Strategy | Meaning |
|---|---|
| compact | everything in one building: halls, plant rooms and support space |
| attached support | hall building(s) with a support block attached |
| separate space types | separate buildings for halls, plant, offices and logistics |
| campus | repeatable hall buildings plus shared site services, phased |

Shell construction comes from the public catalogue, `dcforge-data/catalogue/construction/shell-options.yaml`
(`sd-dc/construction-options@0.1`): precast or tilt-up concrete, steel frame / PEMB, containerised modular,
tension fabric (temporary), hybrid, and mass timber or SIPs for support space. Ratings there are relative,
shell-only estimates; cost and lead time are not published until sourced.

Output: a block plan (buildings, yards, roads, setbacks), building and yard areas, and a **site brief** in the
existing `sd-dc/brief@1` format (see `reference-sites/`: boundary, setbacks, climate, grid, IT by hall, power,
cooling, phasing, targets). The brief is what the other sd-dc tools already read:

| Tool (sd-dc repo) | Takes from the brief | Gives back |
|---|---|---|
| `site-placement/` | yard plant, boundary, setbacks | rule-checked yard layout, cable and pipe quantities |
| `cooling-sim/` | IT load, loops, climate | units per loop, peak demand, PUE, water |
| `power-sim/` | grid, IT load, topology | point-of-connection behaviour (IndustroML components) |
| approach 2 | each hall's envelope | row blocks and rack grid |

## 6. Shared data model {#data-model}

| Level | Schema | Written by | Read by |
|---|---|---|---|
| site | `sd-dc/brief@1` (exists), extended with `space_strategy`, `construction`, `amenities` | approach 3 | site-placement, cooling-sim, power-sim, approach 2 |
| hall | `sd-dc/whitespace-request@0.1` (new) | approach 3 or a person | approach 2 |
| cluster | generator request (TOOLKIT.md section 3) | approach 2 or a person | approach 1 |
| layout | `sd-dc/rack-layout@0.2` | approach 1 | viewer, exporters, 3D build, service |

Every level carries provenance the same way as the layout: each figure says whether it is published, derived, an
estimate, an allowance or user-set, and child outputs keep a reference to the parent config and version they came
from.

## 7. Automation: quick sketches and MCP {#automation}

**Quick sketches in code.** Each approach gets a pure-Python generator like `core.generate`: standard library only,
deterministic, no network, so it runs in the CLI, the service and the browser (Pyodide). Planned:
`sketch_site(brief_request, catalogue) -> site_plan` and `sketch_whitespace(whitespace_request, catalogue) ->
hall_plan`. Sketches are block-level (rectangles, areas, counts), fast enough to run on every input change.

**MCP.** The service already exposes an MCP endpoint (`service/refarch_service/mcp.py`, `POST /mcp`) with
`list_architectures`, `list_servers`, `compatibility`, `search_equipment`, `generate_layout`, `get_layout`,
`explain_check`, `override`, `submit_correction` and `export`. Planned additions:

| Tool | Input | Output |
|---|---|---|
| `sketch_site` | site request (MW, mix, halls, amenities, strategy, construction) | site plan + brief, saved as a config |
| `sketch_whitespace` | whitespace request | hall plan + cluster requests per block |
| `list_configs` / `get_config` | kind filter / config id | configs from the account store |
| `submit_job` | config id + version, job type, options | job id in state `submitted` (never runs without approval) |
| `get_job` | job id | state, logs, artefact links |

All tools return provenance with every figure and refuse to fill gaps silently, as the generator does now.

## 8. Heavy work: a queued, approved job pipeline {#jobs}

Some outputs are slow or cost money: a full FreeCAD model of racks, halls and buildings, CFD runs, IFC/STEP
export and rendered fly-throughs. These run as **jobs**, never inline.

| Job type | Runs | Existing code (sd-dc repo) |
|---|---|---|
| FreeCAD model build | headless `freecadcmd` | `dcforge/models3d/fc_build.py`, `dcforge/models3d/build_rack.py`, `site-placement/freecad_verify.py` |
| Hall CFD | OpenFOAM on rented CPU | `cfd-cabinet-cooling/` (see `COMPUTE-OPTIONS.md`) |
| Real-time twin calibration | twin model against CFD | `digital-twin/`, `liquid-twin/` |
| Model review page | FreeCAD to GLB + static viewer | `model-review/` |
| Fly-through | FreeCAD to Blender | `flythrough/` |

States: `draft -> submitted -> approved -> running -> done | failed` (and `cancelled`).

- **Who approves.** An admin (service role `admin`) approves; the submitter cannot approve their own paid job.
  Free local jobs (for example a FreeCAD build on the team's own machine) can be auto-approved by a policy flag.
- **Limits.** Each job carries an estimated compute cost and wall time before approval, and a hard cap the runner
  enforces. Nothing paid or heavy starts without an approved record.
- **Where it runs.** A runner process polls approved jobs (local workstation, a container host, or rented compute
  for CFD). Runners are registered and scoped to job types.
- **Artefacts.** Written to object storage under `jobs/<job-id>/` (FCStd, STEP, IFC, GLB, CFD fields, reports),
  with checksums.
- **Versioning.** A job references the config id and the exact request version (hash) it was made from. When the
  config changes, its job results show as out of date instead of disappearing.

## 9. Phased plan {#phases}

| Phase | Scope | Status |
|---|---|---|
| 0 | Approach 1, saved layouts in the service, management stack | built |
| 1 | Home page, saved configs (browser and account), mockups of 2 and 3, construction options catalogue, this plan | this change |
| 2 | `sketch_whitespace` generator + whitespace config kind + MCP tool; hall plan view | next |
| 3 | `sketch_site` generator writing `sd-dc/brief@1`; block plan view; hand-off to site-placement, cooling-sim, power-sim | later |
| 4 | Job queue: schema, approval flow, a local FreeCAD runner, artefact store; then CFD on rented compute | later |
| 5 | Cluster stack (Slurm / Kubernetes / Run:ai) definitions in the Software section | when defined |

## 10. Open decisions {#decisions}

1. Should whitespace and site configs live in the existing saved-layouts table (new `kind` column) or their own tables?
2. Who can approve jobs, and should free local jobs auto-approve?
3. Where do job artefacts live for the hosted service (the deployment's bucket, or a separate one)?
4. Is the site sketch block-level only, or should phase 3 already place yard plant (via site-placement)?
5. Which shell construction options need sourced cost and lead-time figures first?
