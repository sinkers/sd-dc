# Example: yard layout for a 50 MW hall of GB300 racks

A synthetic project for the site-placement tool. It is not a real site and not a design. It exists to show a layout
whose connections all come from an ontology, at a size where writing the links by hand would be tedious: 124 pieces
of plant, 13 relations, 172 links.

## Basis

| Item | Value | Source |
|---|---|---|
| Rack | NVIDIA GB300 NVL72, 135 kW, about 90 % of heat to liquid and 10 % to air | Lenovo Press LP2357, GB300 NVL72 product guide. Other vendors publish 132 to 142 kW |
| Racks | 370, giving 49.95 MW of IT load | 50 MW divided by 135 kW |
| Heat to liquid, to air | 44.96 MW, 4.99 MW | 90 % and 10 % of the IT load |
| Site, hall | 330 m x 230 m rectangle, one 180 m x 64 m hall | Invented |
| Power | 24 lineups, 12 on each long wall: transformer, generator and power train, feeding one hall inlet each. Four groups of five duty and one reserve at 2.5 MW of IT load a lineup | Invented |
| Liquid cooling | 36 dry coolers of 1.5 MW in six groups of six (five duty), one pump plant a group | Invented |
| Air cooling | Four chillers of 2 MW (three duty), two pump plants | Invented |
| Plant sizes, clearances, feeder make-ups, unit costs | See `catalogue.json`, `rules.json`, `connections.json` | Invented. No value is taken from a standard or a real project |

Costs are in nominal US dollars and cover conductor metal and installed pipe only, at invented rates. They rank
layouts against each other. They are not an estimate.

## Files

`build_config.py` writes every JSON file here, so the example can be changed in one place and rebuilt.

| File | Holds |
|---|---|
| `ontology.industroml.json` | 15 classes and 13 relations in three domains, as an IndustroML ontology document. The project uses this one. Diagrams: `ontology_electrical.png`, `ontology_mechanical.png`, `ontology_data.png` |
| `ontology.json` | The same ontology in the legacy form, kept to show both give the same 172 links and the same ontology rule result |
| `layout-A-rows.json` | Transformers in a row 35 m from the hall, generators in a second row 55 m out |
| `layout-B-inline.json` | Each lineup close-coupled in a line: power train, transformer, generator |
| `search.json` | Seven variables: five shared by the 24 lineups, two by the six cooling groups. Starts from B |
| `out/` | Plans, results and the log of every layout tested |

No layout file contains a link. The engine pairs members of each class and writes the links for every layout it tests.

## Run

```
python3 build_config.py
python3 ../placement.py links    project.json --layout layout-B-inline.json
python3 ../placement.py evaluate project.json --layout layout-A-rows.json --plot
python3 ../placement.py evaluate project.json --layout layout-B-inline.json --plot
python3 ../placement.py search   project.json --method anneal --iters 900 --seed 4
```

## Results

All three layouts pass the 14 rules. Figures are from the files in `out/`.

| Layout | LV 5,000 A feeder, m | Conductor, t | Dry cooler pipe run, m | Cost |
|---|---|---|---|---|
| A, rows | 1,440 | 274.7 | 943 | 5,868,334 |
| B, in line | 612 | 125.2 | 943 | 4,101,009 |
| C, search (best of 796 layouts tested, 525 passing) | 408 | 85.1 | 852 | 3,476,401 |

The search moved each transformer beside the outboard end of its power train, brought the generators 5.8 m nearer
the hall, and moved the pump plants and dry coolers towards the end walls as far as the search range allows. Annealing from four seeds ended between 3,476,401 and 3,682,983: the search finds a good layout, not a proven
best one.

Deleting one generator from layout B fails rule G-03 with `PT-N7 has no Generator`.

## Not modelled

- Redundancy is not checked. The ontology says every power train has a transformer and a generator; it does not say
  the hall survives the loss of a lineup.
- LV supplies to the pump plants are recorded in the ontology but not routed.
- No crane or installation-order rule is applied.
- MV cable, pipe and fibre take rectilinear routes. Only LV feeders are routed on tray around plant.
