# dcforge toolkit: contract between the data layer, the viewer and the 3D models

Status: working contract, 7 Dec 2026. Change it here first, then in code. Paths to data (`catalogue/`, `data/`,
`equipment/models`, `ontology/`) are in the dcforge-data repo; see `../DEPLOY-CONTRACT.md` for the mapping
(`data/*.yaml` rules are `catalogue/rules/`, research is `catalogue/research/`, `equipment/models` is `catalogue/models`).

Brief: the rack layout must beat a typical rack-layout workbook. Rack *types* in the main view (C01-C10 shown
once), a top-down floor layout with hot/cold aisle or containment, click a rack for its elevation in a side
panel, click an item for what it is and everything it connects to. Max demand, nameplate and derating on every
item and rack; blanking panels drawn; hover detail that enlarges 1U items so their text stays readable; facility
figures. A toolkit: everything researched goes in a database, and a cluster is built by picking an architecture,
a GPU, a server model and a count. An ontology of how everything connects. 3D models of every item, starting with
the B300 options, then GB300 NVL72.

## 1. Ownership (who edits what)

| Stream | Owns | Must not edit |
|---|---|---|
| A data layer | `tools/refarch.py` and new `tools/*.py` (not viewer), `catalogue/`, `ontology/`, `db/`, `data/`, `equipment/models/**` additions such as blanking panels | `tools/viewer/`, `equipment/models3d/` |
| B viewer and builder | `tools/viewer/` (new), `tools/render_html.py` (becomes a thin wrapper) | `refarch.py` internals; ask A through this file |
| C 3D models | `equipment/models3d/`, `equipment/poc/` | `equipment/models/**` facts (may add `faces` features with method and tolerance) |
| E cabling | `tools/refarch/cabling.py`, `tools/cabling_demo.py`, `data/cabling.yaml`, cabling report | `core.py` (asks A), `tools/viewer/` (asks B) |
| G mgmt sizing + storage | `catalogue/software/{sizing,virtualisation,mgmt-servers}.yaml`, `data/storage-sizing.yaml`, storage `equipment/models/**` additions, §11 | `core.py`, `tools/viewer/`, `equipment/models3d/` |
| H thermal / CFD link | `tools/refarch/thermal.py`, `tools/to_cfd.py`, `tools/thermal.py`, `data/thermal.yaml`, `out/*/cfd/`, `out/thermal/`, §12 | `core.py` (asks A), `tools/viewer/` (asks B), `cabling.py` (calls it), the sd-dc repo and the deployed twin |
| I service | `service/` (REST + MCP service, auth, user data, corrections), §13 | `core.py` (asks A), `tools/viewer/` (asks B), catalogue YAML except through an approved correction PR |

## 2. Database (A)

- YAML stays the source of truth under git. `tools/build_db.py` builds `db/refarch.sqlite` (tables: equipment,
  facts with provenance, ports, power_ports, liquid_ports, face_features, architectures, fabrics, role_equipment,
  node_options, sources, compatibility) and `db/catalogue.json` (one file the browser loads).
- `compatibility`: which servers can fill an architecture's node role, derived from GPU platform, NIC count and
  speed, and cooling; each row gives the reason. Builder choice order: architecture, GPU platform (B300, GB300, B200, ...),
  server (any vendor that matches), count.

## 3. Generator API (A)

- `refarch.core.generate(request: dict, catalogue: dict) -> layout dict`, no filesystem access, pure Python plus
  the standard library, so the builder page can run it in Pyodide. The CLI wraps it.
- request: `{arch, variant, gpu, node, nodes, rack_kw, nodes_per_rack, bf3_mode, hall: {containment: hac|cac|open,
  racks_per_row, max_row_length_mm, row_end_clearance_mm, rack_w_mm, rack_d_mm, cold_aisle_mm, hot_aisle_mm, row_order},
  facility: {factors...}}`.
- Row split (`plan_hall`): `hall.racks_per_row` (count; default auto, rows of at most `max_racks_per_row` = 16, split
  evenly) and `hall.max_row_length_mm` (physical, optional). Row length = racks x rack width + in-row CDUs x CDU width
  + 2 x `row_end_clearance_mm`. The stricter wins: when the count rule's split leaves a row longer than the limit, the
  pod is split into the fewest rows of even length that fit (CDUs are re-counted per candidate row, since a row's CDU
  count follows its heat to liquid). `row_end_clearance_mm` defaults to 0 with provenance `allowance` (no end-of-row
  clearance inside the row; the hall perimeter `perimeter_mm` is outside it); set it for end doors or service space.
  `max_row_length_mm` has no default (no limit). CLI: `refarch.py generate --max-row-length-m 9.6
  [--row-end-clearance-mm 600]`; builder: "Max row length (m)" and "Pick best row length" (runs `cabling.shape_search`).

## 4. Layout `sd-dc/rack-layout@0.2` (additions to 0.1, A writes, B reads)

```
racks[].type                      # rack type id, e.g. "C" ; racks with an identical slot signature share it
rack_types[] {id, title, members: ["C01".."C10"], member_ranges: "C01-C10", slots, zero_u, totals}
racks[].slots[] includes blanks:  {u, ru, equipment: "blank-1u"|"blank-2u", role: "blank"}   # every free U
racks[].position {row, index, x_mm, y_mm, rot_deg, front: "N"|"S"}       # top-down, origin hall corner
hall {containment, rows[] {id, racks[], front, aisle_front: cold|hot, length_mm, length_parts {racks_mm, cdus_mm,
      end_clearance_mm}}, aisles[] {id, kind: hot|cold, x0,y0,x1,y1, contained: bool}, extent_mm {w, d},
      cdus[] {id, x_mm, y_mm}, max_row_length_mm, row_end_clearance_mm, row_length_rule,
      row_split[] {pod, racks, racks_per_row, rows, count_rule, constrained_by: racks_per_row|max_racks_per_row|
      max_row_length_mm}, prov {max_row_length_mm, row_end_clearance_mm, length_mm}}
      checks: "hall: row length" OK (longest row vs the limit) or "hall: row <id> length" FAIL (one rack plus its
      CDUs is longer than the limit; the split stops at one rack per row)
racks[].network                   # network racks only (auto templates; project templates have none):
  {tier: leaf|spine|core|mixed, scope: su|pod|cluster, group, su (scope su: the home SU, else null),
   sus [SUs whose GPU nodes link to switches in this rack], fabrics [fabric ids racked here], roles {role: n},
   part, parts (k of n racks of the group), basis}
racks[].title, racks[].type_title # e.g. "Leaf · SU 1 (compute + storage fabrics) · 1 of 2", "Spine · compute fabric";
                                  # rack_types[].title uses type_title ("Leaf · one SU (compute fabric)")
devices[].role_index              # switches in network racks: the switch's index within its role (wiring order)
power (per device in devices[] and summed per rack and per rack type, in kW):
  nameplate_kw      PSU capacity usable at the stated redundancy (N+1 or N+N), the workbook "nameplate"
                    where the vendor gives PSU count and rating but no usable redundancy scheme, N+N is assumed
                    (half the PSUs active: 2+2 for four, 6+6 for twelve) and the basis says "estimate ...
                    redundancy assumed"; request power.psu_redundancy_assumed changes it (null = count as 0 kW)
  max_demand_kw     vendor-published maximum system power; null + basis when unpublished
  typical_kw        vendor typical
  derating          factor applied to nameplate (per item; rack value = weighted)
  design_kw         nameplate x (1 - derating)  (the workbook "design load")
  distribution_kw   nameplate x 1.125 (configurable)
  to_liquid_kw / to_air_kw   design x DLC capture split
  basis {field: "published|derived|estimate: <text>"}
facility {method: "CDCDP", lines[] {n, item, calc, input, kw}, it_design_kw, it_nameplate_kw, critical_other_kw,
          growth_kw, peak_kw, ups_losses_kw, lighting_kw, cooling_liquid_kw, cooling_air_kw, facility_kw,
          service_kva, service_a, generator_kw, pue_indicative, heat_to_liquid_kw, heat_to_air_kw}
cables[].length_m                 # from rack positions: manhattan over the tray + rise/fall + slack
devices[].connections_summary {fabric: count}
```

### 4.1 Network racks by tier and scope (A, 8 Dec 2026)

Auto templates rack switches by tier and scope instead of packing every switch role in turn:
- **Which SU a leaf serves** comes from `core.node_leaf_links(fab, n_nodes, n_leaves, su_nodes)`, the one function
  holding the node-to-leaf index math (rail-optimised: blocks of `block_nodes` or the SUs one leaf's downlinks hold,
  rails over planes; otherwise leaf pairs over even node ranges). `wire_fabrics` cables from it and
  `Gen.network_groups` groups leaves by it before racking, so the plan and the wiring cannot drift; `assign_su`
  re-derives each network rack's SUs from the cables and adds a `network rack <id> SUs` WARN if they ever differ.
  Switches carry `role_index` and `wire_fabrics` takes them in that order (device order is rack order, which is no
  longer index order). Project templates keep device order.
- **Groups**, in rack order: leaf racks per SU (`scope: su`); leaf racks per pod when a rail-optimised block spans
  several SUs (`scope: pod`, e.g. ERA HGX B300 32 nodes = SUs 1-8; every leaf whose SUs fall inside that block,
  converged leaves included, goes with it); cluster leaves with no GPU-node links (storage-only leaves, spare leaves);
  spine racks; core racks. A leaf pair that straddles an SU boundary (leaf pairs over even node ranges) sits with the
  SU holding most of its node links; `network.sus` lists every SU it serves. Within a group: fabric order, then index.
- **Packing**: each group is packed top-down (patch panel, OOB switch, then the switches) under
  `facility.network_rack_kw` (default 30 kW on the pack basis) and the rack U; a group that does not fit one rack
  splits into several racks of the same group (`part` k of `parts`). When every switch fits one rack, one rack holds
  them all (`group: all`, `scope: cluster`, tier `mixed` unless all switches share a tier).
- **Ids**: `N01`.. in group order (SU 1 leaves first, spines after the leaf racks). Rack types still group racks with
  identical slots (and the same tier and scope), so per-SU leaf racks of the same shape share a type.
- **Placement**: `cabling.optimise` needs no network rule: cable length pulls each SU's leaf racks next to that SU's
  compute racks (spines settle between SUs). Example cable totals (8 Dec 2026, default placement) moved between
  -3.5 % and +1.9 % against the old role-by-role packing; network racks +0 to +2 per layout.

## 5. Ontology (A)

`ontology/gpu-cluster.yaml` in IndustroML-Ontology 0.2 format (see
IndustroML's `examples/ontologies/gb300_50mw_yard.yaml`): classes (gpu-node, nvl72-rack, compute
tray, nvlink switch tray, power shelf, ew-leaf/spine, conv-leaf/spine, oob, storage, mgmt, head node, ufm, pdu,
manifold, cdu, patch panel, blank), relations across data, electrical, mechanical domains with multiplicity, medium,
connector, and `same: rack|row` constraints. One overlay per architecture variant with its multiplicities.
`tools/check_ontology.py layout.json` validates a generated layout against it. `ontology/index.html` renders it.

## 6. 3D models (C writes, B reads)

- `equipment/models3d/<equipment-id>/model.glb`: metres, Y up, origin front-bottom-left of the chassis (same datum
  as `faces`), front face toward -Z. Each positioned feature is its own named node: `feat:<face>:<feature-id>` with
  the same ids as the equipment YAML `faces` features (ports, PSUs, fans, buttons, LEDs, labels, liquid connectors).
- `equipment/models3d/<equipment-id>/model.json`: `{id, lod, tolerance_mm, method, sources[], nodes: {node-name:
  {feature, kind, label, bbox_mm}}}`.
- `equipment/models3d/index.json`: every model with lod and status.
- Also `.step` per item and front/rear annotated PNGs, as in the DGX B200 proof of concept.
- `tools/../equipment/models3d/build_rack.py layout.json --rack C01`: assembles a rack GLB from item GLBs at their U
  positions (blanks included), falling back to a box for items without a model.

## 7. Viewer (B)

One static folder per layout (works from `share`, offline except CDN libraries):
- **Floor** (default): top-down hall, racks drawn to footprint, coloured by type, hot and cold aisles shaded,
  containment drawn, CDUs; rack labels and kW. Click a rack: side panel with its elevation.
- **Rack types**: one elevation per type with its member list (C01-C10) and quantity, power block (nameplate,
  max demand, derating, design, distribution, limit, liquid/air), fit block (U used, blanked, weight).
- Elevation: every U drawn, blanking panels shown, hover enlarges the item (1U items readable) with a tooltip;
  click an item: detail panel with spec sheet, ports, every connection grouped by fabric with the far end
  clickable (jumps floor and elevation), and the 3D model of the item when one exists (three.js, feature
  highlight).
- **Facility**, **BOM**, **Fabrics**, **Checks**, **Cables**, **Ontology** tabs.
- Network racks (8 Dec 2026): the **Fabrics** tab opens with a "Network racks" table (rack, tier, scope / SU, fabrics,
  switches by model, U used, kW design / limit, title; click a rack for its elevation). On the **Floor**, network
  racks carry a badge coloured by tier (leaf, spine, core, mixed) with the SU or pod span; each row shows its
  physical length (red over `hall.max_row_length_mm`), and the key lists every row's length, the limit and what
  constrained the split. A builder run with "Pick best row length" adds `layout.shape_search {table, basis}`, drawn
  on the Floor tab.
- **Builder** page (`builder.html`): pick architecture, GPU, server, count, hall options; runs the generator in
  Pyodide against `db/catalogue.json` and opens the result in the same viewer.
- **Workflow home** (`index.html` of the `--builder` folder; the builder is `builder.html` beside it): the three
  entry approaches (cluster: built; whitespace and site: mockups, not implemented), saved configs from this browser
  (`configs.js`, localStorage) and the signed-in account (`/api/layouts`), Software and automation status, and the
  workflow plan (`workflows.html` renders `docs/WORKFLOWS.md`). The builder saves and opens configs
  (`#cfg=<id>`, `#layout=<id>`, `#new`). `home.json` carries the catalogue summary, examples placed under
  `examples/<name>/`, and `catalogue/construction/shell-options.yaml`.

## 8. Examples to produce first

B300: ERA HGX B300 (16, 32 nodes), SuperPOD B300 XDR (1 SU), SuperPOD B300 Spectrum-X, NCP-derived HGX B300, with
at least an air node (Supermicro SYS-822GS-NB3RT, DGX B300) and a liquid node (Supermicro SYS-422GS-NB3RT-LCC,
Dell XE9780L). Then GB300 NVL72: ERA GB300 NVL72 (4 racks), SuperPOD GB300 (1 SU).

## 9. Software on the management servers (A writes, B reads)

Status: contract 7 Dec 2026 (stream A). Data: `catalogue/software/layers.yaml`, `catalogue/software/tools/*.yaml`,
each architecture's `control_plane:` block. Facts about tools come from `../cluster-ops/data/features.yaml` (tool ids
`features_tool`, capability cells with sources) plus host minimums with their own sources; nothing is inferred.

- **Layers** (`layers.yaml`): `boot` (PXE/DHCP/TFTP, iPXE/HTTP boot), `provisioning` (bare-metal lifecycle and OS
  imaging), `cluster-mgmt` (cluster management and health), `fabric-ib` (InfiniBand subnet/fabric manager),
  `fabric-eth` (Ethernet switch config and fabric telemetry), `fabric-nvlink` (NVLink fabric manager), `oob`
  (BMC/Redfish), `config-mgmt`, `virtualisation`, `kubernetes`, `scheduler` (Slurm or other batch), `ai-platform`
  (NVIDIA AI Enterprise, Run:ai, NIM, Dynamo), `observability`, `storage-client`, `source-of-truth`. Each layer lists
  the features.yaml capability ids that define it; a tool "fills" a layer where those cells say yes/partial.
- **Tool** (`tools/<id>.yaml`): `{id, name, features_tool, layers{layer: yes|partial, basis}, runs_on {hosts[] {role,
  count_min, count_ha, cpu, ram_gb, disk_gb, networks[oob|inband-mgmt|provisioning|fabric-ib|fabric-eth],
  source}}, licence, sources[]}`; any figure not published is `null` with `not_published: <where looked>`.
- **Architecture** `control_plane {source, stack {layer: {tool | "unspecified", quote, src}}, hosts[] {host_role,
  qty, device_role (mgmt-node|ufm|...), spec (published text), cpu_cores, ram_gb, services[tool]}}`: what the RA
  itself publishes; a layer it does not name is `unspecified`.
- **Request**: `software: {stack: {layer: tool-id}}` overrides the RA per layer; `software: false` omits the block.
- **Layout** `software`:
  ```
  software {stack {layer: {tool, source: ra|request|unspecified, quote}},
            hosts[] {device, host_role, rack, spec, services[] {tool, layer, networks[], ports}},
            unplaced[] {tool, host_role, reason},
            sizing_basis {host_role: text}, checks[] {check, status: OK|WARN|SHORT, detail}}
  ```
  Hosts are the layout's management devices (`mgmt-node`, `ufm`, ...) in device order, assigned to the RA's host roles
  in the order the RA lists them. Checks: every required layer has a tool (else WARN "unspecified"); each tool's
  host count >= its published HA count; each host's published spec >= the sum of its tools' published minimums
  (WARN where either side is unpublished). Layout checks also list them (`check` prefixed `software:`).
- Viewer: the Software section draws layers x hosts (Stack); `devices[].services[]` repeats the per-device list.
  Overview, physical-server, hypervisor-cluster and management-service views: section 11.1.
- As built (A, 7 Dec): `stack[layer]` = `{tool, source: ra|request|unspecified|not-applicable, quote, fills: yes|partial,
  also[] (other RA-named tools that fill it), basis}`. Layer choice: the RA's own assignment (`control_plane.stack`,
  e.g. UFM = IB fabric, Slurm = scheduler, NMX = NVLink), else the first RA-named tool that fills the layer.
  `fabric-ib|eth|nvlink` are `not-applicable` when the architecture has no such fabric. `hosts[]` add `disk_gb`,
  `networks`, `needs {cpu, ram_gb, disk_gb, unpublished[], basis[]}`, `fit` ("OK on ram_gb ..." | "UNDERSIZED: ..." |
  "unknown: ..."). Tool minimums apply by cluster size band (`managed_devices` = devices with an OOB cable).
  Published host minimums: `catalogue/software/hosts.yaml` (BCM 11, Mission Control 2.5 = 10 control nodes, UFM 6.25,
  NetQ 5.3, Kubernetes, MAAS, Run:ai, Slurm HA, xCAT); Mission Control role hardware is in a login-gated guide (not read).
- Workload: `layout.architecture.workload {classes[training|inference|inference-agentic], basis, ra_terms[], quotes[],
  src}`; classes only where the RA's words say so (`tools/apply_workload.py`, research in `data/ra-workload.yaml`).

## 10. Cabling: placement, trays, media, structured cabling (E writes, A wires, B reads)

Status: contract 7 Dec 2026 (stream E). Module `tools/refarch/cabling.py` (stdlib only, no I/O, runs in Pyodide
beside `core.py`); rules and sources in `data/cabling.yaml` (`sd-dc/cabling-rules@0.1`); research in
`reports/2026-12-07-cabling-trays-and-structured-cabling.md`.

- **Call**: `cabling.optimise(layout, options=None) -> layout` (same dict, fields added; the input's racks are moved
  in place when placement is on). `options`: `{rules: <data/cabling.yaml as a dict; default = cabling.DEFAULT_RULES>,
  placement: {enabled: true, method: anneal|constructive|none, iters: null (auto), seed: 1, keep_pods: true,
  cooling_rows: true, fixed: [rack ids], row_kw_max: null}, structured: auto|on|off, media: {fabric: [allowed media]},
  trays: {overrides of rules.trays}, objective: {max_weight, quadratic_l0_m, media_cost: {media: weight}}}`.
  `cabling.shape_search(request, catalogue, options, racks_per_row=[...])` calls `core.generate` per row length and
  keeps the best optimised layout (hall shape is A's; this only picks `hall.racks_per_row`). `hall.max_row_length_mm`
  in the request applies to every candidate, so no candidate's rows exceed it; table rows `{racks_per_row,
  racks_per_row_used, limited_by, rows, longest_row_m, max_row_length_m, over_length, total_m, max_m, over_reach,
  energy, area_m2, same_as (a candidate the length cut to an already-run split), best}`; best = fewest rows over
  the length, then links over reach, then placement energy. `options` go to the generator as `request.cabling`.
- **Placement** (racks only; rows, slots, aisles, CDUs and busways stay where `plan_hall` put them): racks are
  permuted over the existing slots. Constraints: same pod; racks with liquid load only in rows with CDUs and the
  row's liquid kW within its active CDU capacity; `row_kw_max` per row (busway); `fixed` racks stay. Objective
  (lower is better, lexicographic as in `sd-dc/site-placement`): links over reach, then
  `sum(L) + max_weight * sum(L^2) / quadratic_l0_m` over cross-rack data links (the quadratic term stands in for
  the maximum), L = routed length. Start = best of the generated order and a constructive placement (network racks
  on the slots nearest the hall's tray centroid, then each compute rack greedily), then simulated annealing (swap
  two racks or move to a free slot), then descent. Deterministic for a seed.
- `layout.placement {objective, method, seed, iters, before {total_m, max_m, over_reach, energy, order[]},
  after {...}, moved[] {rack, from {row, index}, to {row, index}}, constraints[], basis}`.
  `racks[].position` and `hall.rows[].racks` are rewritten; `racks[].position.slot` = `<row>-<index>`.
  Busway feed cables and CDU pipes of a moved rack are re-pointed to its new row's busway/CDU (`b` changes).
- **Trays** `layout.trays[] {id, tier, kind: fibre|copper|power, type: fibre-runner|wire-basket|busway, size,
  fitting_radius_mm (null = not published), area_mm2, run: row|cross, row, width_mm, depth_mm, parallel (side-by-side
  trays of that size), z_mm (underside), path [[x_mm, y_mm], ...] (row trays span the full row between the end cross
  trays; segments list only where cables run), fill_pct (max over segments), fill_limit_pct, weight_kg_m (max over
  segments, published weights only), weight_unknown_n, support_span_mm (longest published span covering the load +
  growth; null = no published rating), cables [] (cable and trunk ids), segments [] {id, x0, y0, x1, y1,
  n, area_mm2, fill_pct, kg_m, kg_unknown, by_fabric {fabric: n}}}`. Power tier entries (`type: busway`, `busway: BW-..`)
  copy `hall.busways` and carry no cables.
  Tiers stack above the rack row (`layout.tray_tiers[] {tier, kind, z_mm, lateral_from_front_frac, y_by_row{row: mm}}`):
  power busway lowest (from `hall.busways`), then copper, then fibre, spacing from rules; cross trays at the row
  ends and every `cross_every_racks` slots join the rows on each tier.
- **Cables**: every data cable gets `route [] ` (segment ids in order; `[]` for same-rack), `tier`, `media`
  (`dac|acc|aec|aoc|mmf|smf|cat6a|nvlink-copper|power|pipe`), `media_form` (e.g. "OSFP 2xDR4"), `reach_m`,
  `reach_m` is the published reach; the media is chosen against `reach_m x rules.reach_use_frac` (0.9, NVIDIA's
  "under 90% of media max distance"). `length_m` (routed: rise from the device to the tray + tray path + lateral to the drop + fall + service loop per end,
  x (1 + slack), rounded up to 0.1 m, rule in `layout.cabling.length_rule`), `length_m_direct` (the value core wrote),
  `over_reach` (bool), and in structured mode `structured {trunk, panel_a, panel_b, cord_a_m, cord_b_m,
  mated_pairs, loss_db, budget_db}`.
- **Structured** `layout.structured {mode: point-to-point|structured, reason, threshold {rule, value}, links,
  trunk_m_total, cord_m_total, trunks [] {id, a_rack, b_rack, fibres, od_mm, bend_radius_mm, connector, cables [],
  length_m, route []}, panels [] {rack, ports (one MPO port per link), fibres, ru_needed (ports / 72 per RU),
  ru_patch_existing, ru_free (u_free + generator blank fill), ok}, loss {budget_db, worst_db, worst_cable, basis}}`.
  One trunk set per rack pair (96F/144F, the sizes with published OD and weight). In structured mode a link's
  `length_m` = cord + trunk + cord (fibre path); physical metres are `trunk_m_total + cord_m_total`. Optical links between racks
  go port -> cord -> rack panel -> trunk -> panel -> cord -> port; copper (DAC/ACC/AEC), AOC and same-rack links stay
  point-to-point.
- **Summary and checks**: `layout.cabling {rules_version, length_rule, media_mix {media: n}, by_fabric {fabric:
  {n, total_m, max_m, media}}, total_m, max_m, over_reach, trays {tier: {type, width_mm, parallel, max_fill_pct}},
  checks [] {check, status: OK|WARN|FAIL|INFO, detail}}`; checks also appended to `layout.checks` prefixed
  `cabling:` (reach, tray fill per segment, bend radius vs fitting radius, tier separation power/data, tier spacing,
  clearance to ceiling/sprinkler when `rules.hall.ceiling_mm` is given, patch panel RU, loss budget).

## 11. Management-plane sizing, virtualisation and storage (G writes data, A codes, B reads)

Status: contract 7 Dec 2026 (stream G). Brief: show the config of the management software: minimum spec and
redundancy per platform, run it on bare metal or (preferred option) on a virtualisation layer, with every base spec met at
the vendor's recommended values for the cluster's node count, not the bare minimum; add storage, starting with all-flash
1U EBox-style nodes with a base TB per GPU. Facts only; no product is recommended. Report:
`reports/2026-12-07-management-sizing-and-storage.md`.

**Data (G):**
- `catalogue/software/sizing.yaml` (`sd-dc/software-sizing@0.1`): `tools.<tool-id>.roles[] {role, layer, count {min, ha},
  networks, virtualisation {v: supported|unsupported|appliance-only|unstated, hypervisors, src}, deploy (appliance-only |
  on-switch | per-gpu-node, optional), bands[] {by: nodes|gpus|managed_devices|ib_nodes|switches|hosts|series|ingest_gb_day,
  min, max, minimum {cpu_cores, ram_gb, disk_gb, disk_type, iops}, recommended {...}, ra_spec {ref}, observed, formula,
  per: instance|aggregate, conf, src}, not_published}`, `ra_specs.<id>` (NVIDIA RA control-plane server specs) and
  `sources.<key>`. Tool ids = `catalogue/software/tools/*.yaml` ids, plus `etcd` inside `kubernetes`, `observability`,
  `dhcp_dns_pxe`, `ansible`, `registry`, `bastion`, `confluent`, `ufm_appliances`.
  `hosts.yaml` (§9) stays the minimum-only view; `sizing.yaml` supersedes it for §11.
- `catalogue/software/virtualisation.yaml` (`sd-dc/virtualisation@0.1`): `host_rule` (overcommit, N+1, host-count formula,
  anti-affinity), `hypervisors[] {id, host_min, overhead {ram_gb, cpu_cores, formula, planning {ram_gb, cpu_cores, conf}},
  ha {min_hosts, quorum, witness}, failover_rule, shared_storage, licence, gpu_passthrough}`, `vendor_support[] {tool, role,
  virtualised, hypervisors, quote, src}`.
- `catalogue/software/mgmt-servers.yaml` (`sd-dc/mgmt-servers@0.1`): candidate 1U servers `{id, cores_max_total,
  ram_gb_max, ram_gb_64gb_dimms, drive_bays[], psu[], weight_kg, depth_mm, sources}` + `fit_rule`.
- `data/storage-sizing.yaml` (`sd-dc/storage-sizing@0.1`): `guidance[]` (NVIDIA per-GPU figures with source), `defaults`,
  `rule`, `systems.<id> {equipment, node_usable_tb by drive config, efficiency, read_gbs, write_gbs, min_nodes, increment,
  ports, power, ha}`. Equipment facts in `equipment/models/<vendor>/*.yaml` (equipment@0.2) with `capacity` and
  `performance {read_gbs, write_gbs, iops, basis}`.

**Request (new keys, all optional):**
```
mgmt: {deploy: bare-metal|virtualised (default bare-metal), hypervisor: proxmox-ve|vmware-vsphere-vcf|nutanix-ahv|
       openshift-virtualization|kubevirt|kvm-libvirt|harvester (required when virtualised),
       sizing: minimum|recommended (default recommended), ha: true (default true),
       server: <mgmt-servers.yaml id> (default: first that fits), overcommit: {cpu: 1.0, ram: 1.0},
       failures_to_tolerate: 1, allow_unstated: true, allow_estimates: false,
       ufm: software|appliance (default: appliance when the RA names one), extra_tools: [registry, bastion, ...]}
storage: {system: <data/storage-sizing.yaml systems id> | false, tb_per_gpu: <usable TB, default from defaults>,
          perf_gbs_per_gpu: {read, write} (default from defaults), tier: standard|enhanced (SuperPOD tiers),
          drive_config: <system's config id>, spare_nodes: 0}
```

**Algorithm (A):**
1. Scale: `nodes` (compute nodes), `gpus`, `managed_devices` (§9), `ib_nodes` (HCA ports + IB switches), `switches`
   (Ethernet + NVLink switches), `hosts` (= managed_devices).
2. For each tool in `software.stack` (§9) and each extra tool: every role in `sizing.yaml`; pick the band containing the
   scale value; resolve the level by `resolve_rule` (recommended -> RA spec of this RA family -> another NVIDIA RA's spec,
   named -> formula -> minimum, each fallback stated); instances = `count.ha` if `ha` else `count.min`.
   `per: aggregate` figures are spread over the instances (ceil). A role with no figure at any level is `spec: null,
   status: unpublished`. Tools co-located by the RA (e.g. Mission Control admin-K8s runs NetQ, NMX-M, AHR) keep one
   instance list per RA host role and sum their tools' specs onto it.
3. Placement: `deploy: bare-metal` -> one server per instance (or per RA host role); `virtualised` -> a VM per instance
   except tools whose `vendor_support` is `unsupported`/`appliance-only` (stay physical) and `on-switch`/`per-gpu-node`
   roles (no management host). `unstated` -> VM with a WARN.
4. Hypervisor hosts: `host_rule.hosts` with the chosen server's `cores_max_total`, `ram_gb_64gb_dimms` and the
   hypervisor's `overhead.planning` (published where given, else labelled estimate); anti-affinity of replicas; N+1.
5. Servers: for bare metal, the smallest catalogue server meeting each instance's spec; for virtualised, the server
   chosen for the hypervisor hosts. Physical-only tools (UFM software, appliances) are added as their own devices.
6. Storage: see `data/storage-sizing.yaml rule`: `nodes = max(ceil(gpus*tb_per_gpu / node_usable_tb),
   ceil(gpus*read / node_read), ceil(gpus*write / node_write), min_nodes)`, rounded up to `increment`, + `spare_nodes`;
   racks = ceil(nodes*ru / free RU per storage rack); ports and power summed from the equipment file.

**Layout (new top-level blocks):**
```
mgmt {deploy, hypervisor, sizing, ha, scale {nodes, gpus, managed_devices, ib_nodes, switches},
      instances[] {tool, role, n (1..count), layer, band {by, min, max}, level_used (recommended|ra_spec:<id>|formula|minimum|
                   estimate|unpublished), spec {cpu_cores, ram_gb, disk_gb, disk_type, iops}, placement (vm|bare-metal|
                   appliance|on-switch|per-gpu-node), host, networks[], src[], note},
      vms[] {name, tool, role, vcpu, ram_gb, disk_gb, host},
      hypervisor_hosts {hypervisor, server, count, per_host {cores, ram_gb, disk_gb}, overhead {cpu_cores, ram_gb, conf},
                        demand {vcpu, ram_gb, disk_gb}, capacity {vcpu, ram_gb, disk_gb} (count x (host - overhead)),
                        capacity_after_failure {...} (count - failures_to_tolerate), quorum {min_hosts, ok}, basis},
      servers[] {model, count, role (hypervisor|bare-metal:<role>|appliance), spec_needed, spec_ceiling, device_ids[]},
      totals {servers, ru, power_kw_nameplate (from catalogue item), vcpu, ram_gb, disk_gb},
      checks[] {check, status: OK|WARN|SHORT, detail}}
storage {system, equipment, drive_config, gpus, tb_per_gpu {v, src}, perf_gbs_per_gpu {read, write, src},
         required {usable_tb, read_gbs, write_gbs}, per_node {raw_tb, usable_tb, efficiency {v, basis}, read_gbs, write_gbs},
         nodes {by_capacity, by_read, by_write, vendor_min, increment, spare, chosen, driver}, provided {usable_tb,
         read_gbs, write_gbs, headroom_pct}, racks, ru, ports[] {speed_gbps, count, fabric}, power {typical_kw, max_kw},
         weight_kg, ha {failures_tolerated, basis}, checks[]}
```
Storage nodes and management servers also appear as `devices[]` in racks (roles `storage`, `mgmt-node`, `hypervisor`,
`ufm`), replacing the RA's placeholder management items where the RA leaves the model open.

**Checks** (also in `layout.checks`, prefixed `mgmt:` / `storage:`): every role has a spec at the requested level
(WARN on fallback, SHORT-free WARN on `unpublished`); every instance's spec <= its host's ceiling; hypervisor demand <=
capacity after `failures_to_tolerate` hosts fail (SHORT otherwise); hosts >= hypervisor `ha.min_hosts` and >= max
replicas + 1; no `unsupported`/`appliance-only` tool in a VM; count >= `count.ha` when `ha`; storage provided >= required
on capacity, read and write, nodes >= vendor minimum; storage ports fit the storage fabric's leaf ports (WARN if unknown).

### 11.1 Software section: the management stack (A codes, B reads)

Status: contract 8 Dec 2026. `core.plan_clusters(layout, catalogue)` runs on the final layout (both `mgmt.deploy`
modes, and in report-only project mode) and adds to `mgmt`; pure standard library.

```
mgmt.clusters[] {id (<tool>/<role>), name, tool, role, kind (k8s|ha-pair|active-standby|quorum-set|independent-replicas|
                 replicas|standalone), layer, placement (vm|bare-metal|appliance|mixed),
                 tools[] {tool, name, layer, via, catalogue_tool},
                 members[] {n, vm (name or null), host (HVn | RA host role | ...), device, placement, spec},
                 ha {kind, replicas, count_ha, quorum (majority, k8s/quorum-set only), tolerates, basis, conf, src, rule},
                 anti_affinity {required (VM replicas), distinct_hosts, members, ok}, co_located_with[] (cluster ids on the
                 same physical hosts), grouping {conf: derived, rule}, src}
mgmt.not_clustered[] {tool, role, placement (on-switch|per-gpu-node), reason}
mgmt.physical[] {device, equipment, model, rack, u, ru, device_role, host_role, kind (bare-metal|hypervisor|appliance),
                 spec {published (RA text, appliances), cpu_cores, ram_gb, disk_gb, needed {cpu_cores, ram_gb, disk_gb,
                       basis, unpublished[]}, ceiling {cpu_cores, ram_gb} (mgmt-servers.yaml), basis},
                 power_kw (device nameplate), power_basis, runs[] {tool, name, role, layer, as (os|hypervisor|appliance),
                 n, of, via}, vms[], clusters[]}
mgmt.hypervisor_hosts += {name, hypervisor_name, failover_rule, quorum {rule, witness, src},
                          hosts[] {host (HVn), device, vms[], load {vcpu, ram_gb, disk_gb}, usable {vcpu, ram_gb}, fits}}
mgmt.instances[].host_device   now also set for bare-metal and appliance instances (null when not placed)
mgmt.cluster_stack {status: "not defined", candidates[] {tool, role, name, layer, services[], ra_count, src},
                    ra_hosts[] {device, host_role, rack, u}, rule}
mgmt.hypervisor_hosts.scope   "management stack only: the cluster stack (...) is not defined yet and is not sized ..."
```

- **Management stack vs cluster stack** (8 Dec 2026). This section plans the management stack only. The cluster
  (workload) stack, i.e. what schedules and runs work on the GPU nodes, is not defined yet: roles in the `scheduler`
  or `ai-platform` layers, and the `slurm`, `runai` and standalone `kubernetes` tools (`core._cluster_stack`). They are
  not sized, not placed and get no VMs; `plan_mgmt_storage` lists them in `mgmt.cluster_stack.candidates` as the RA's
  candidates only. Kubernetes inside a management role (Mission Control `admin-k8s`, which hosts NetQ, NMX-M and
  observability) stays a management service. Servers the RA draws only for the cluster stack (e.g. Slurm login nodes
  on bare metal) stay in the racks as `physical[].kind: cluster-stack` with empty `runs`, listed in
  `cluster_stack.ra_hosts`. The hypervisor capacity therefore covers management VMs only.
- **Unpublished figures stay null**: a VM sized from its services' own requirements keeps a figure none of them
  publishes as `null` (e.g. BCM gives no core count: `vcpu: null`, shown "not published"), not 0.

- **Grouping** (conf `derived`): one cluster per (tool, role); its members are that role's instances (§11 step 2), so
  every VM belongs to exactly one cluster. The same clusters appear on bare metal, with devices as members.
- **Kind** (conf `derived`, rule in `ha.rule`): a role that hosts Kubernetes (`tool == kubernetes` or `kubernetes` in
  its `services`) is `k8s`, with the etcd majority quorum from `kubernetes/control-plane`'s note. Otherwise the kind is
  read from the role's published count note (`count.note`, else the band's, else the note of the first service it
  hosts, named in `ha.basis` as "via tool/role"): "HA pair"/"peers" -> `ha-pair`; "active + passive", "primary +
  backup", "backup", "standby" -> `active-standby`; "quorum", "majority", "odd member" -> `quorum-set`; "no
  clustering" -> `independent-replicas`. No matching note -> `replicas` with `ha.conf: unpublished` and the basis
  "HA model not published". One member -> `standalone`. A role may carry `ha_model {kind, basis, src, conf}` in
  sizing.yaml; it is then used as given (conf `published` unless stated).
- **Members**: VMs -> `host` HVn and `device` from `vm_hosts`; bare-metal -> the RA host role's devices in order
  (instance n on device n, wrapping), or the `bare-metal:<tool>/<role>` server's `device_ids`; appliance-only roles are
  not put on the RA's hosts (`host: "not placed (separate appliance)"` when the catalogue has no item for them).
- **Physical**: every device whose role is one of `mgmt-node, mgmt-extra, hypervisor, ufm, head-node, support-node,
  mgmt, appliance, storage-mgmt`, plus any `software.hosts` device. `runs` = the instances placed on it, then any other
  tool the RA's host role lists (`via`); a hypervisor host runs the hypervisor and lists its VMs.
- **Checks** (prefixed `mgmt:`): `hypervisor host HVn capacity` SHORT when the VMs placed on a host exceed its usable
  vCPU or RAM (host minus overhead); `anti-affinity <tool>/<role>` WARN when VM replicas share a host.
- `generate` now gives each `bare-metal:<tool>/<role>` server group its own `mgmt-extra` devices (before, every group
  listed the first ones).
- **Viewer** (`views7.js`): Software is a top-level section beside Infrastructure (switch at the left of the tab bar),
  with its own tabs: **Overview** (one diagram: physical management servers -> VMs -> management services -> tools,
  plus the "cluster stack not defined yet" panel), **Physical servers**, **Hypervisor cluster** (virtualised only;
  states that its capacity is management-only), **Management services** and **Stack** (layers x hosts; the scheduler
  and ai-platform layers show "cluster stack · not defined yet"). URL `#software/<overview|physical|hv|services|stack>`;
  the older `?sw=physical|hv|clusters` still works. Devices open the device panel; service chips jump to the service.

## 12. Thermal: CFD and twin link, run status, air-load placement (H writes, A wires, B reads)

Status: contract 7 Dec 2026 (stream H). Brief: "we are going to need a link back into our CFD for optimising the rack
layouts for air load, should show if CFD has been run for it or not." Module `tools/refarch/thermal.py` (stdlib, no
I/O, Pyodide-safe like `cabling.py`); config `data/thermal.yaml` (`sd-dc/thermal-config@0.1`, merged over
`thermal.DEFAULTS`, request `thermal:` overrides both). Report `reports/2026-12-07-layout-cfd-link.md`.

- **Air inputs and hash.** `thermal.air_inputs(layout, cfg)` = per rack `{id, row, index, x_mm, y_mm, w_mm, d_mm, rot_deg,
  front, rack_u, air_kw (= totals.to_air_kw), liquid_kw, airflow_m3s, airflow_cfm, airflow_basis}` (airflow: a device's
  published `thermal.airflow_cfm.max`, else heat to air / (rho cp x design dT)), containment (kind + aisles), pods (two
  rows facing one hot aisle; twin row A = lower y), coolers (fan walls at both pod ends, N+redundancy modules sized from
  the pod's air kW, `cooler_plan`), `supply_temp_c`, `design_delta_t_k`, calibration. `thermal.input_hash(inputs)` =
  `sha256:<16 hex>` of that, basis text excluded. A run belongs to the hash it was run for; any change -> `stale`.
- **Limits.** Named by class (`inlet_class`, default A2) with the user-configured numbers in `data/thermal.yaml`
  (defaults labelled user-configurable, not quoted from ASHRAE text); `limit_basis` allowable|recommended; each rack is
  capped at the lowest published device `thermal.inlet_c.max` in it. `margin_c = limit_c - inlet_peak_c`.
- **Layout `thermal`** (`thermal.attach(layout, runs, cfg, case)`; `runs` = `out/<x>/cfd/status.json` `runs[]`, or
  none in Pyodide):
  ```
  thermal {schema: "sd-dc/thermal@0.1", status: not-run|twin-estimate|cfd-run|stale, status_label, input_hash,
           inputs_summary {air_kw, airflow_m3s, airflow_cfm, racks, pods, unpaired_rows, containment, coolers[],
                           supply_temp_c, design_delta_t_k, calibration},
           limit {class, basis, max_c, source, hot_margin_k},
           runs[] {id, kind: twin-estimate|cfd-run, date, input_hash, current, tool, max_inlet_c, max_inlet_peak_c,
                   verdict, hot_spots[], scenarios{} (twin) | case_id, solver, solver_version, end_time, convergence,
                   mesh {cells, base_cell_m}, state: complete|partial|no-results, over_limit[], report (cfd)},
           latest {cfd, twin, any}, per_rack {rack: {inlet_c, inlet_peak_c, limit_c, limit_basis, margin_c, source,
           run, stale}}, hot_spots[], verdict,
           case {input_hash, cfd_input, pods[] {pod, case_dir, twin_hall, twin_dir, estimate {cells_est, instance,
                 minutes_est, usd_on_demand_est, basis}, commands {twin_headless, twin_interactive, cfd_mesh_smoke_local,
                 cfd_ec2, register_after}}},
           placement {...}  (when the air pass ran)}
  ```
  Status order: a complete CFD run for the current hash > a twin run for it > `stale` (runs exist, none for this hash)
  > `not-run`. `per_rack` comes from the best run; on `stale` it is the last run's values with `stale: true`.
- **Case + preset** (`tools/to_cfd.py out/<x>/layout.json`): `out/<x>/cfd/cfd_input.json` (`sd-dc/cfd-hall-input@0.1`),
  per pod `<pod>/case/` (STL-driven OpenFOAM case in the FreeCAD export contract: `system/cfd_export_params.json`,
  `constant/triSurface/*.stl`, `system/<DCFORGE_CFD_PARAMS_FILE>`, `make_dicts` -> `$DCFORGE_CFD_GENERATOR` (a project's STL case generator);
  runs with the public `run.sh` / `remote/ec2-run.sh` unchanged), `<pod>/case-hall/` (public parametric case-hall view,
  `hallParameters` + `rack_loads.csv`), `twin/<layout>-<pod>/` (digital-twin hall directory: `hall.json` with inline
  schedule and `rack_map`, `export_params.json`), and `status.json` (`sd-dc/thermal-runs@0.1`: `runs[]`, `case`).
- **Runs** (`tools/thermal.py`): `twin <layout> [--compare]` (headless `dthall` steady state, design + every single fan
  wall module off; records a `twin-estimate`), `register-cfd <layout> <case>` (reads `postProcessing/r<tag>_inletT|
  inletTmax`, time-averaged from `averageFrom`; records a `cfd-run`), `status <layout> [--write]`, `optimise`.
  Nothing here launches EC2; the command and the cost/time estimate are in `thermal.case.pods[].commands|estimate`.
- **Air placement** (`thermal.place(layout, options, cabling_options)`, request `thermal.placement {enabled, w_air,
  w_cable, n1, seed, iters}`): racks permuted over the existing slots under cabling.py's constraints; objective
  lexicographic (cable links over reach, then rack-scenario pairs over the inlet limit, then `w_cable x cable energy /
  start + w_air x air cost / start`); air cost = kW-weighted peak inlet rise over supply, design + worst single module
  off, from `thermal.zonal_steady` (the twin's steady state solved algebraically; matches `dthall` to 0.000 K on both
  examples). Re-routes with `cabling.apply_placement` + `route_and_check`. Record `thermal.placement {objective,
  weights, evaluator, before{cable_total_m, cable_max_m, over_reach, cable_energy, air_cost_k, design_exposure_k,
  n1_exposure_k, design_peak_rise_k, n1_peak_rise_k, mean_rise_k, rack_scenarios_over_limit, max_design_inlet_peak_c,
  order}, after{...}, moved[], constraints[]}`.
- **Asks.** A: in `generate`, after `cabling.optimise`, call `thermal.place(layout, request.thermal, request.cabling)`
  when `request.thermal.placement.enabled` (default off for project templates), then `thermal.attach(layout,
  runs=None)`; carry `data/thermal.yaml` into `db/catalogue.json` as `catalogue.thermal_config`; in `make_examples.py`
  pass `out/<x>/cfd/status.json` runs to `attach` (or run `tools/thermal.py status <layout> --write` after generating).
  B: header badge from `thermal.status` + `status_label` (grey not-run, amber twin-estimate, green cfd-run, red stale;
  tooltip: `input_hash`, latest run date/tool); floor plan rack fill by `per_rack.margin_c` (null = no colour; hatched
  when `stale`), `hot_spots` outlined; a Thermal panel with limits, coolers (`inputs_summary.coolers`), runs table,
  `placement` before/after (as the Trays placement panel), and a "Run CFD" box showing `case.pods[].commands`
  (twin first, then local mesh smoke, then the EC2 command with `estimate`), marked "not run by the viewer".

## 13. Service: sign-in, saved layouts, overrides and reviewed corrections (I owns `service/`)

Brief: show where a value is an estimate; let users override values in the UI and save them; Google
sign-in once live, so we see who uses it and users can keep their own data; an override can be submitted as a
correction to the main database, applied after review and approval. This is Backlog item 1 (service + MCP) plus that.

### 13.1 Decision note (ADR style)

**Context.** The catalogue is YAML in git with per-fact provenance (`{v, conf, src, note}`), built into
`db/catalogue.json` and `db/refarch.sqlite` by `tools/build_db.py`. `refarch.core.generate(request, catalogue)` is pure.
Users now need private, mutable data (layouts, overrides, their own equipment) and a way to feed corrections back.

**Decisions, each with its trade-off.**

| # | Decision | Trade-off accepted |
|---|---|---|
| D1 | **The catalogue's source of truth stays YAML in git.** The service never writes the catalogue tables directly. | Corrections reach users only after a merge and a rebuild (minutes to days), not at once. In return every catalogue fact keeps one history (git blame, PR review) and the Pyodide builder, the CLI and the service read the same file. |
| D2 | **User data lives in the service DB**: users, sessions, API tokens, layouts (+ content-addressed layout blobs), overrides, private equipment, corrections, the audit/usage log. | Two stores to back up (DB and git). Nothing users type can corrupt the published catalogue. |
| D3 | **An approved correction becomes a YAML change made by the service**: a branch + PR on the data repo (`sinkers/dcforge-data`) for a maintainer to merge (`REFARCH_APPLY_MODE=pr`, default), or a direct commit to the base branch (`commit`), or nothing (`off`: reviewer applies by hand and records the ref). | A PR is a second human step after approval; `commit` removes it but puts an unattended writer on the branch. PR is the default because git is where provenance lives and branch protection stays meaningful. |
| D4 | **The published `catalogue.json` is rebuilt from git** (`tools/build_db.py` after merge, then `POST /api/admin/catalogue/reload`, or a CI job that ships a new image). | The service needs a clone of the repo (and a bot token) only to apply corrections; generating needs `catalogue.json` alone. |
| D5 | **Postgres in production, SQLite in dev and tests, through one thin data layer** (SQLAlchemy Core, `service/refarch_service/db.py`; JSON columns, ISO-8601 UTC text timestamps so both engines behave the same). | No ORM and no Alembic yet: `create_all` creates the schema; the first schema change after go-live adds Alembic. |
| D6 | **One service module, three doors** (sd-dc PLAN.md §1a): `service.py` holds every operation as plain dicts in and out with the acting user passed in; FastAPI REST, MCP over HTTP (`POST /mcp`) and MCP over stdio call it. Permission checks live in `service.py`, so no door can skip them. | FastAPI is a dependency the cable-sizing service avoids; it buys cookie/session handling, request validation and an OpenAPI page for free. |
| D7 | **Google sign-in by hand-rolled OIDC** (authorization code + PKCE S256, state, nonce, ID-token signature, `iss`, `aud`, `exp`, `email_verified`, optional `hd`/domain allow-list) with httpx + PyJWT, not Authlib. | About 150 lines we own; in exchange the IdP is mockable with an httpx transport in tests and there is no hidden session middleware. |
| D8 | **Server-side sessions**: the cookie holds a random 256-bit id; the DB holds its HMAC. Role changes and sign-out take effect on the next request. | One DB read per request (cheap; cached per request). |
| D9 | **Provenance on every value written.** In the service: `{conf: user \| approved-correction, by, when, evidence}`. In the YAML written by an approved correction: the fact's `conf` is the evidence basis the reviewer confirmed (one of the seven equipment@0.2 words, since the validator enforces them and the viewer's estimate flag reads them) and its `src` is a new source entry `corr-<id>` whose note says `approved-correction #id: submitted by X <date>, approved by Y <date>`. | "approved-correction" is not a `conf` word in git: it is the source. Writing it as `conf` would break the equipment validator and hide whether the number is published or an estimate. |

### 13.2 Auth

- **Google OIDC**: `GET /auth/login?next=/viewer/` sets a signed, 10-minute, HttpOnly `refarch_oidc` cookie with state,
  nonce and the PKCE verifier and redirects to Google (`scope=openid email profile`, `code_challenge_method=S256`,
  `prompt=select_account`, `hd=<first allowed domain>` as a hint only). `GET /auth/callback` checks state, exchanges
  the code with the verifier and client secret, verifies the ID token against Google's JWKS (RS256, `iss`, `aud`,
  `exp`, `nonce`), requires `email_verified`, and when `REFARCH_ALLOWED_DOMAINS` is set requires the email domain (and
  `hd` when present) to be in it. `POST /auth/logout` deletes the session.
- **Session cookie** `refarch_session`: HttpOnly, Secure (forced in prod), SameSite=Lax, 14 days sliding
  (`REFARCH_SESSION_DAYS`). CSRF: SameSite=Lax plus every state-changing `/api` call must be JSON
  (`Content-Type: application/json`) and, when the browser sends `Origin`, it must equal `REFARCH_PUBLIC_URL`.
- **Roles**: `user` (default), `reviewer` (review queue, approve/reject, apply), `admin` (everything a reviewer does,
  plus assign roles, usage report, purge, catalogue reload). Emails in `REFARCH_BOOTSTRAP_ADMINS` become admin on first
  sign-in; after that only an admin assigns roles. Nobody reviews their own correction unless
  `REFARCH_ALLOW_SELF_REVIEW=1` (single-maintainer dev only).
- **API tokens** for MCP clients and scripts: `POST /api/tokens` returns the token once; the DB keeps a SHA-256.
  Sent as `Authorization: Bearer rfa_...`; a token acts as its user with that user's role.
- **Dev mode** (`REFARCH_MODE=dev`): `GET /auth/dev-login?email=&role=` signs in without Google and every page and
  `/api/meta` says `DEV LOGIN - NOT FOR PRODUCTION`. The route is not registered in prod mode, and the service refuses
  to start in dev mode when `REFARCH_PUBLIC_URL` is not `http://localhost`/`127.0.0.1`, and refuses to start in prod mode
  without the Google client id and secret, a session key of at least 32 bytes, an `https://` public URL and a
  `REFARCH_DATABASE_URL`.
- **Secrets** are read from the environment at start-up only: `REFARCH_GOOGLE_CLIENT_ID`, `REFARCH_GOOGLE_CLIENT_SECRET`,
  `REFARCH_SESSION_KEY`, `GH_TOKEN` (bot), `REFARCH_DATABASE_URL` (holds the DB password). They are provisioned from
  a secret manager at run time (never values in files). Nothing logs them; the access log redacts the query string of `/auth/callback` (the one-time code).

### 13.3 Data model (service DB)

```
users          id, email (unique), name, sub (Google subject, unique), hd, role user|reviewer|admin, disabled,
               created_at, last_login_at
sessions       id_hash (pk, HMAC of the cookie value), user_id, created_at, expires_at, dev
api_tokens     id, user_id, name, token_hash, created_at, last_used_at, revoked_at
layout_blobs   hash (pk, sha256 of canonical layout JSON), gz (gzip bytes), size, created_at
layouts        id, owner_id, title, request (json), overrides (json: the overrides applied, with provenance),
               layout_hash -> layout_blobs, catalogue_version, visibility private|link, share_token, created_at, updated_at
overrides      id, owner_id, scope equipment|device|rack|rule|architecture, target (equipment, device, rack or arch id; "request" for rule),
               path (json list), value (json), note, evidence (json), layout_id (null = all my layouts), active,
               created_at, updated_at
private_equipment  id, owner_id, equipment_id ("u<owner>-<slug>"), item (json), note, created_at, updated_at
corrections    id, submitter_id, override_id, scope, target, path, old_value, new_value, basis (conf word claimed),
               evidence {url, document, page, note}, status submitted|approved|rejected|applied|apply_failed|withdrawn,
               reviewer_id, review_comment, reviewed_at, applied_ref (PR url | commit sha | manual ref), applied_at,
               apply_error, created_at
events         id, at, user_id, kind usage|audit, action, object_kind, object_id, detail (json, small), ip
```

`events` is both the usage log and the audit trail. `usage` rows (sign-in, generate, layout read, MCP call) are
purged after `REFARCH_USAGE_RETENTION_DAYS` (default 400); `audit` rows (role changes, overrides, corrections and
reviews, token issue/revoke, layout share) are kept (`REFARCH_AUDIT_RETENTION_DAYS`, default 0 = forever). `detail`
carries ids and a request summary (`arch, node, nodes, sus, overrides count`), never a request body, header, cookie or
token. Purge runs at start-up and on `POST /api/admin/purge`.

**How an override is applied** (`refarch_service/overrides.py`): stream A's core takes `request.overrides[] {target:
equipment:<id>.<path> | device:<id>.<path> | rack:<id>.<path> | rule:<request.path>, value, note, by}` and tags every
figure it touches `conf: user` (A status, "Overrides"). The service turns the user's stored overrides into that list
(`by` = the user's email, `note` = `override #<id> <date>; <note>`), so an override has one implementation, in core.
Only `architecture` overrides, which core does not take, are applied by the service on a copy of that architecture.
Precedence: overrides already in the request < my overrides for all layouts < this layout's < inline overrides in the
call. Private equipment joins `catalogue.equipment` for its owner only. The layout keeps core's echo in
`layout.overrides[]` (with `applied`) and gets `layout.service_overrides[]` (id, scope, target, path, value,
provenance `{conf: user, by, when, override_id, note, evidence}`). With no overrides the result is exactly
`core.generate(request, catalogue)`; with overrides it is exactly `core.generate` of the same request carrying the same
`overrides[]` (both tested). `device` and `rack` overrides belong to one layout (ids come from the layout) and cannot
become catalogue corrections. `compatibility` is not recomputed for overridden items (documented limit).

### 13.4 API (REST; MCP tools call the same functions)

| Method and path | Who | Does |
|---|---|---|
| `GET /api/health`, `GET /api/meta` | anyone | liveness; version, mode, catalogue version (sha256 prefix + built date + git sha when known), auth provider, capabilities |
| `GET /api/whoami` | anyone | `{signed_in, user {id, email, name, role}, login_url, dev}` |
| `GET /api/catalogue/architectures`, `/servers?gpu=&cooling=&vendor=&arch=`, `/compatibility?arch=`, `/equipment/{id}`, `/search?q=&category=&vendor=` | signed in | browse and search; equipment includes my private items and my overrides marked |
| `POST /api/generate` `{request, layout_id?, overrides?: [...], save?: {title}}` | signed in | layout with my overrides applied; `save` stores it |
| `GET/POST /api/layouts`, `GET/PUT/DELETE /api/layouts/{id}`, `GET /api/layouts/{id}/layout?part=` | owner | CRUD; private by default |
| `POST /api/layouts/{id}/share` `{enabled}` | owner | creates or revokes a share token; `GET /api/shared/{token}` reads it without sign-in |
| `GET/POST /api/overrides`, `PUT/DELETE /api/overrides/{id}` | owner | overrides `{scope, target, path, value, note, evidence?, layout_id?}`; a second set of the same scope/target/path/layout updates it |
| `GET/POST /api/equipment/private`, `DELETE /api/equipment/private/{id}` | owner | my own equipment items |
| `POST /api/corrections` `{override_id \| scope,target,path,value, basis, evidence {url, document, page, note}}` | signed in | submit; at least one of url or document required |
| `GET /api/corrections?mine=1&status=` | submitter: own; reviewer: all | list with status |
| `GET /api/corrections/queue` | reviewer | submitted corrections awaiting review |
| `GET /api/corrections/{id}` | submitter or reviewer | detail + audit trail |
| `POST /api/corrections/{id}/withdraw` | submitter | while `submitted` |
| `POST /api/corrections/{id}/review` `{decision: approve\|reject, comment, basis?}` | reviewer, not the submitter | approve may confirm or change the basis |
| `POST /api/corrections/{id}/apply` | reviewer | YAML patch + branch + PR (or commit); `applied_ref` = PR url or sha |
| `POST /api/corrections/{id}/mark-applied` `{ref}` | reviewer | for `rule` corrections (code defaults) and `off` mode |
| `GET /api/layouts/{id}/export?format=json\|request\|pdf\|pptx` | owner / share | exports hook: json and request now; pdf and pptx return 501 until Backlog 2/3 register an exporter |
| `GET/POST/DELETE /api/tokens` | signed in | personal API tokens |
| `GET /api/admin/users`, `PUT /api/admin/users/{id}` `{role, disabled}` | admin | role assignment |
| `GET /api/admin/usage?days=` | admin | who used it: per user, counts per action, last seen |
| `POST /api/admin/purge`, `POST /api/admin/catalogue/reload` `{rebuild?}` | admin | retention; reload `catalogue.json` (optionally run `tools/build_db.py` in the repo clone first) |

**Correction apply.** Supported targets: equipment items under `equipment/models/**` (the field becomes a fact
`{v, conf: <basis>, src: [corr-<id>], note}` and a `sources[]` entry `corr-<id>` (`kind: other`, evidence title,
url, page, `public: false` unless the evidence URL is public and the submitter ticked public)), seed items and
architecture files (plain value replaced, plus a `corrections:` list entry at the top of the file with the same
provenance). `rule` corrections change code defaults (`core.DEFAULTS`) and are approved then applied by hand
(`mark-applied`). Mechanics: `git fetch` the base (`REFARCH_GIT_BASE`, default `ref-arch`), a temporary worktree on
`refarch/correction-<id>`, ruamel.yaml round-trip patch (comments and order kept), the equipment validator on the
patched file, commit with trailers `Correction-Id`, `Submitted-by`, `Approved-by`, `Evidence`, push with `GH_TOKEN` via a
credential helper that reads the environment, `gh pr create`. Failure sets `apply_failed` with the error; retry is
allowed.

**MCP** (`POST /mcp`, Streamable HTTP, JSON-RPC 2.0, no SDK, bearer token or session; `python -m
refarch_service.mcp_stdio` with `REFARCH_API_TOKEN` for a local client): `list_architectures`, `list_servers`,
`compatibility`, `generate_layout` (saves a private layout, returns id, summary and links), `get_layout(id, part)`,
`explain_check(id, check)`, `override`, `submit_correction`, `export`, plus `search_equipment`.

### 13.5 Review workflow

```
override (mine, conf user) --submit--> submitted --review(approve)--> approved --apply--> applied (PR url | sha)
                              |  ^                 \--review(reject)--> rejected (comment to submitter)
                              |  withdraw                               apply error --> apply_failed --apply--> ...
                              v
                         withdrawn
PR merged -> tools/build_db.py -> catalogue.json -> reload -> the value now has conf <basis>, src corr-<id>;
the submitter's override still exists and can be deleted (the viewer shows "now in the catalogue" when equal).
```

Every transition writes an `audit` event; `GET /api/corrections/{id}` returns them as the status trail the submitter
sees.

### 13.6 Deployment

See `../DEPLOY-CONTRACT.md` (where code and data live, how the catalogue is fetched, environment variables).
