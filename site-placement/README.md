# site-placement

Rule-checked placement of yard plant: transformers, power skids, generators, chillers and the like around a building.
The tool tests a layout against a rule list, reports pass or fail on every rule, costs the cable and pipe the layout
needs, and searches a parametric layout for the cheapest arrangement that passes every rule.

Nothing about a site, a vendor or a rule value is in the code. Everything comes from JSON files that live with the
project, outside this repository. The `example/` folder is synthetic: every figure in it is invented.

## Use

```
pip install -r requirements.txt
python3 placement.py rules                                   # rule types and their parameters
python3 placement.py evaluate example/project.json --plot    # test one layout
python3 placement.py search   example/project.json           # find the cheapest passing layout
python3 placement.py links    example/project.json           # what the ontology connects to what
python3 -m pytest tests -q
```

`evaluate` exits 0 when the layout passes and 1 when it does not. A layout passes only when every `must` rule and
every `feasibility` rule passes.

Outputs go to the `out` folder named in the project file:

| File | Content |
|---|---|
| `tested_log.csv` | One row for every layout tested: verdict, rules not met, shortfall, cost, variables |
| `tested.jsonl` | The full layout of every test, keyed by the test number in the log |
| `<name>.result.json` | Every rule with required and measured values, link lengths and costs, installation order, crane standings, geometry |
| `<name>.layout.json`, `<name>.variables.json` | Best layout found by `search` |
| `<name>.png` | Plan to scale: every object named or keyed, worst pair of each clearance rule dimensioned, installation order and crane standings. `plot(..., stage=(first, last))` draws a build stage |

## Configuration

`project.json` names the other files, relative to itself.

| File | Holds |
|---|---|
| site | `boundary` polygon, `buildings` (polygon, tags), `openings` (p1, p2, approach, tags), `gates`, `fixed` objects (rect, height, tags), `overhead_lines`, named `points`, `no_tray` rectangles |
| catalogue | `types`: `kind` (IndustroML asset kind, read by IndustroML ontologies), `body` and `plinth` [length, width], `height`, `tags`, `lift` {radius, points}, `ports` {name: [dx, dy, z]}, `faces` {name: "+x" \| "-x" \| "+y" \| "-y"} |
| rules | `tolerance`, `deck_gap`, `grid_mm`, and `rules`: a list of {`id`, `kind`, `type`, `text`, `source`, parameters} |
| connections | `tray_z`, `standoff`, `avoid`, and `kinds`: cable {cores, csa_mm2, kg_per_mm2_m, cost_per_kg} or pipe {route: "direct", cost_per_m, count} |
| ontology | Optional. What connects to what, as an IndustroML ontology document or in the legacy form. Links are generated from it (see below) |
| layout | `items` {name: {type, x, y, rot, on, group}}, `zones`, `walls`, `move_fixed`, `late`, `links` |
| search | `variables`, `derived`, `require`, `penalty`, and a `layout` template |

Units are millimetres, X east, Y north. `x, y` is the centre of the plinth. `rot` is 0, 90, 180 or 270. `on` names the
item a stacked item sits over. `indoors: true` marks an item standing inside a building.

### Rules

Each rule is one object. `kind` is `must` (compliance) or `feasibility`. `type` selects the test:

| Type | Test |
|---|---|
| `inside_boundary` | Selected shapes lie inside the boundary by `margin` |
| `no_overlap` | Plinths, fixed objects, buildings and solid zones do not share ground |
| `clearance` | Nearest distance between every pair from selectors `a` and `b` is at least `min`, or the height of one of them (`min_from`, `floor`). `unless_walled` drops the requirement to `walled_min` where a wall stands between. `ignore_linked` skips pairs joined by a link |
| `contained` | Each `a` lies inside a zone with `zone_tag` by `margin` |
| `face_zone` | The zone `depth` deep in front of a named `face` is free of the `obstacles` |
| `opening_zone` | The ground in front of each tagged building opening, for `depth`, is free of the `obstacles` |
| `access_side` | A clear strip of `width` along one side of each zone |
| `route` | A vehicle path of `width` from a `from` gate to the `to` points; reports the clear width found |
| `crane` | An installation order exists with a crane standing (`base`) inside lift radius for every lift, reached from a gate by a `travel_width` path |
| `links_routed` | Every link finds a tray route |
| `ontology` | Every relation of the ontology holds in the layout at its multiplicity |
| `stack` | Every stacked pair is in `allow` |

Selectors pick shapes: `{"tag": "gen"}`, `{"type": ["TX"]}`, `{"name": [...]}`, `{"items": "all"}`, `{"fixed": "all"}`,
`{"fixed_tag": ...}`, `{"moved": true}`, `{"boundary": true}`, `{"building": true | tag}`, `{"opening_tag": ...}`,
`{"zone_tag": ...}`, `{"overhead": true}`, `{"walls": true}`, `{"service": [names]}` or `{"service_tag": ...}` (site `services`: named underground routes). Filters: `geom` (body | plinth), `level` (ground),
`min_height`, `not_tag`, `not_fixed_tag`. A list of selectors is their union.

A new requirement is a new entry in the rules file. A new kind of test is a new `r_<type>` method and a line in `RULE_TYPES`.

### Links and cost

A link joins `item.port`, `@site point` or `#fixed object`. Cable links are routed on a grid at tray height around
plinths, fixed objects and `no_tray` areas; the length includes the rise and fall at each end. Pipe links with
`route: "direct"` take the rectilinear distance. Cost is conductor mass times `cost_per_kg` plus length times
`cost_per_m` times `count`. The total over all links is the figure the search minimises.

### Search

`variables` are numeric ranges (`min`, `max`, `step`, `start`) or `choices`. Any value in `derived` or in the layout
template that starts with `=` is arithmetic over the variables. `require` lists expressions that must hold before a
candidate is tested. Candidates are ranked by: must rules failed, feasibility rules not met, total shortfall in mm, cost.
Methods: `anneal` (then a coordinate descent from the best point), `descent`, `sweep` (every combination).
Every candidate tested is logged.

### Connections as an ontology

What connects to what is written once, in an ontology file named by `"ontology"` in the project file, and the engine
generates every layout's links from it. A layout then holds positions only.

The file is normally an [IndustroML](https://github.com/sinkers/industroml) ontology document: JSON or YAML (YAML
needs PyYAML) with `meta.format: "IndustroML-Ontology"` and `meta.version` 0.2 or later. The same document describes
the connections of an IndustroML plant model, so one definition serves layout search here and checking or generating
a model's connections there. `industroml_ontology.py` reads the documented format and maps it to the engine's own
structures; nothing is imported from IndustroML.

```
"meta":      {"format": "IndustroML-Ontology", "version": "0.2"},
"classes":   [ {"id": "transformer", "name": "Transformer", "where": "yard", "kinds": ["transformer"]},
               {"id": "power-train", "name": "Power train", "where": "yard", "kinds": ["ups"]},
               {"id": "hall-inlet",  "name": "Hall inlet",  "where": "hall", "points": ["INLET-1", "INLET-2"]} ],
"relations": [ {"id": "tx-lv", "domain": "electrical", "from": "transformer", "to": "power-train", "multiplicity": "1:1",
                "type": "cable", "medium": "ac_lv_3ph", "service": "LV feeder", "kind": "LV-5000A",
                "from_port": "lv", "to_port": "tx"} ]
```

| IndustroML field | Here |
|---|---|
| class `kinds`, `labels` | Items whose catalogue type has that `kind` and that carry every label as a tag |
| class `points` | Site `points`, or `fixed` objects where the site has a fixed object of that name |
| class `name` | The class name used in reports and links (the `id` if there is no name) |
| class `min`, `where`, `note` | As below |
| relation `domain` | The view |
| relation `kind` | Link kind in the connections file |
| relation `routed: false` | No links: recorded and checked only |
| relation `assign` | `nearest`, `balanced`, or `ordinal` (by name) |
| relation `from_port`, `to_port`, `optional`, `service`, `size`, `note` | As below |
| relation `type`, `medium`, `connector`, `from_role`, `to_role` | Kept with the relation, not used by the engine |

Class `containers` and `assets` and `assign: explicit` are IndustroML features with no meaning for a layout; the
adapter rejects them rather than ignore them.

The legacy form, a dictionary of classes keyed by name, is still read:

```
"classes":   { "Transformer": {"where": "yard", "types": ["TX"]},
               "Power train": {"where": "yard", "types": ["PT"]},
               "Hall inlet":  {"where": "hall", "points": ["INLET-1", "INLET-2"]} },
"relations": [ {"view": "electrical", "from": "Transformer", "to": "Power train", "multiplicity": "1:1",
                "service": "LV feeder", "kind": "LV-5000A", "from_port": "lv", "to_port": "tx"} ]
```

| Field | Meaning |
|---|---|
| class `types`, `tag`, `points`, `fixed` | Which objects belong to the class: items by catalogue type or tag, named site points, fixed objects |
| class `min` | Fewest members a layout may have |
| class `where`, `note` | Used by the diagrams only |
| relation `multiplicity` | Read from : to. `1:1`, `1:N`, `N:1` or `N:M` |
| relation `kind` | Link kind in the connections file. With a kind the relation is drawn as links and costed; without one it is recorded and checked only |
| relation `from_port`, `to_port` | Port names in the catalogue. `{n}` numbers the connections landing on an item (`"in{n}"` gives in1, in2, ...) |
| relation `assign` | `nearest` (default): pairs that minimise total rectilinear distance. `balanced`: nearest, with every 'one' end taking an equal share. `order`: by name |
| relation `optional` | Members left unconnected are not reported |
| item `group` in a layout | Members that both carry a group connect only within the same group |

Pairing is redone for every layout tested, so a search re-pairs plant as it moves. The `ontology` rule type fails a
layout in which a relation does not hold: a class with no member, a member left unconnected, a 'one' end with two
partners, a port that is not in the catalogue. Links written by hand in a layout's `links` are kept and added to the
generated ones; `"ontology_links": false` in a layout turns generation off.

```
python3 placement.py links example/project.json     # every relation and the pairs made for this layout
```

`ontology_diagram.py` draws the same file, in either form, as entity-relationship diagrams, one per view (for example electrical,
mechanical, data). Each relation carries its multiplicity, not a count. It needs Graphviz.

```
python3 ontology_diagram.py <ontology.json> <out folder> --rankdir TB --combined ontology.png
```

`example-gb300-50mw/` is a larger synthetic project built this way: 124 items, 13 relations, 172 generated links. Its
`ontology.industroml.json` is the one the project uses; `ontology.json` is the same ontology in the legacy form, and the
tests check both give the same links, costs and rule results. `example/` still uses the legacy form.

## Method and limits

- Clearances are exact nearest distances between rectangles and polygons (shapely).
- Routes are exact for a circular vehicle of the stated width: obstacles are grown by half the width and the remaining
  ground is tested for a connected path. Turning circles and swept paths are not modelled.
- Crane standings and tray routes use a grid (`grid_mm`, cell edges on multiples of the cell). A standing is accepted
  only where the whole outrigger base is on free cells. A tray gap narrower than one cell may not pass.
- The crane rule removes items one at a time from the finished layout; the reverse is the installation order. A solid
  zone is treated as usable ground until the first item is set in it. Objects named in `late` are set after the lifts.
- Stacked items are not tray obstacles unless `avoid_stacked` is set. An item tagged `tray_over` is not a tray obstacle: a tray may span it. Boom clash with standing plant is not checked.
- Rotation is in 90 degree steps. Items are rectangles.

## Verification in CAD

`freecad_verify.py` rebuilds a result as solids in FreeCAD, re-measures the worst pair of every clearance rule with
`distToShape` and reports any difference from the engine's figure.

## Provenance

Catalogue types and rules carry `source` or `note` fields, and `verified: false` where a figure is assumed or not yet
checked against the governing document. Keep those fields truthful in project configuration. Do not put site data,
vendor documents or project rule values in this repository.
