#!/usr/bin/env python3
"""Write the configuration of the synthetic 50 MW example. Run from this folder: python3 build_config.py

Nothing here describes a real site. The rack figures are published ones; every dimension, rating, clearance and
unit cost is invented for the example and marked so in the files it writes.
"""
import json

M = 1000                                    # metres to millimetres
RACKS, RACK_KW, LIQUID = 370, 135, 0.90     # GB300 NVL72: 135 kW per rack, about 90 % of heat to liquid (see README)
SIDES = (("N", 147 * M, 1, 270), ("S", 83 * M, -1, 90))    # side, wall y, outward direction, rotation of the power train
COLS = [81250 + 12500 * i for i in range(12)]              # twelve lineups along each long wall
NOTE = "invented for the example"


def dump(name, obj):
    with open(name, "w") as f:
        json.dump(obj, f, indent=1)
        f.write("\n")


# ---------------------------------------------------------------- site
points = {}
for side, wall, s, _ in SIDES:
    for i, x in enumerate(COLS):
        points[f"INLET-{side}{i + 1}"] = {"at": [x, wall, 5000]}
for i, y in enumerate((95, 115, 135)):
    points[f"FW-W{i + 1}"] = {"at": [75 * M, y * M, 1500]}
    points[f"FW-E{i + 1}"] = {"at": [255 * M, y * M, 1500]}
points.update({
    "CHW-W": {"at": [75 * M, 143 * M, 1500]}, "CHW-E": {"at": [255 * M, 87 * M, 1500]},
    "UTILITY-A": {"at": [330 * M, 200 * M, 0]}, "UTILITY-B": {"at": [330 * M, 25 * M, 0]},
    "CARRIER-1": {"at": [0, 115 * M, 0]}, "CARRIER-2": {"at": [165 * M, 230 * M, 0]},
    "MMR-1": {"at": [80 * M, 115 * M, 0]}, "MMR-2": {"at": [250 * M, 115 * M, 0]},
    "NW": {"at": [4 * M, 226 * M]}, "NE": {"at": [326 * M, 226 * M]}, "SW": {"at": [4 * M, 4 * M]}, "SE": {"at": [326 * M, 4 * M]},
})
dump("site.json", {
    "_note": "Synthetic site: a 330 m x 230 m rectangle with one 180 m x 64 m hall. Every figure is invented for the example.",
    "boundary": [[0, 0], [330 * M, 0], [330 * M, 230 * M], [0, 230 * M]],
    "buildings": [{"name": "hall", "polygon": [[75 * M, 83 * M], [255 * M, 83 * M], [255 * M, 147 * M], [75 * M, 147 * M]], "tags": ["hall"]}],
    "openings": [{"name": "dock", "p1": [236 * M, 83 * M], "p2": [246 * M, 83 * M], "approach": [241 * M, 77 * M], "tags": ["dock"]}],
    "gates": [{"name": "main gate", "at": [310 * M, 4 * M]}, {"name": "north gate", "at": [40 * M, 226 * M]}],
    "points": points, "fixed": [], "no_tray": [],
})

# ---------------------------------------------------------------- catalogue
def typ(kind, body, plinth, height, tags, ports, radius=30 * M):
    """kind is the IndustroML asset kind: what an IndustroML ontology class selects by."""
    return {"kind": kind, "body": body, "plinth": plinth, "height": height, "tags": tags, "lift": {"radius": radius}, "ports": ports,
            "verified": False, "note": NOTE}

dump("catalogue.json", {"types": {
    "TX": typ("transformer", [3200, 2600], [4000, 3400], 3000, ["hv", "oil"], {"mv": [0, 0, 0], "lv": [0, 0, 2500]}),
    "PT": typ("ups", [14000, 4000], [14600, 4600], 4000, ["power"], {"out": [7000, 0, 4000], "tx": [-7000, -1000, 4000], "gen": [-7000, 1000, 4000]}),
    "GEN": typ("generator", [13000, 3400], [13600, 4000], 4500, ["gen"], {"lv": [6500, 0, 4000], "fuel": [-6500, 0, 500]}),
    "MVSW": typ("switchboard", [16000, 5000], [16600, 5600], 3500, ["hv"], {"in": [8000, 0, 0], "out": [0, 0, 0]}),
    "DC": typ("dry_cooler", [12000, 2400], [12000, 2400], 2800, ["cooler"], {"pipe": [6000, 0, 1000]}),
    "HTP": typ("pump", [12000, 3500], [12600, 4100], 3500, ["pump", "facility-water"], {"coolers": [0, 1750, 1500], "out": [0, -1750, 1500]}),
    "CH": typ("chiller", [12000, 2300], [12000, 2300], 2600, ["chiller"], {"pipe": [6000, 0, 1000]}),
    "LTP": typ("pump", [9000, 3000], [9600, 3600], 3200, ["pump", "chilled-water"], {"chillers": [-4500, 0, 1500], "out": [4500, 0, 1500]}),
    "FUEL": typ("tank", [10000, 3000], [11000, 4000], 3200, ["fuel"], {"out": [0, 0, 500]}),
}})

# ---------------------------------------------------------------- connections (link kinds and unit costs)
CU = {"csa_mm2": 630, "kg_per_mm2_m": 0.00896, "cost_per_kg": 12}
def pipe(rate, count, note):
    return {"route": "direct", "cost_per_m": rate, "count": count, "verified": False, "note": note + " Rate " + NOTE + "."}

dump("connections.json", {
    "_note": "Feeder make-ups and every unit cost are invented for the example. Conductor mass is copper at 8.96 t/m3; cost is conductor metal only.",
    "tray_z": 5000, "standoff": 600, "avoid": "plinth",
    "kinds": {
        "LV-5000A": dict(CU, cores=32, rating="5,000 A", note="transformer or generator to power train. 8 x 630 mm2 per phase and neutral: " + NOTE),
        "LV-4000A": dict(CU, cores=24, rating="4,000 A", note="power train to hall inlet. 6 x 630 mm2 per phase and neutral: " + NOTE),
        "MV": pipe(250, 1, "MV cable, one three-core circuit, buried."),
        "FW-DN150": pipe(450, 2, "Dry cooler to pump plant, supply and return. 1.5 MW at 10 K is 36 L/s."),
        "FW-DN350": pipe(1400, 2, "Pump plant to hall entry, supply and return. 7.5 MW at 10 K is 179 L/s."),
        "CHW-DN250": pipe(800, 2, "Chiller to pump plant, supply and return. 2 MW at 6 K is 80 L/s."),
        "CHW-DN400": pipe(1600, 2, "Pump plant to hall entry, supply and return. 6 MW at 6 K is 239 L/s."),
        "FUEL-DN50": pipe(150, 1, "Bulk tank to generator day tank."),
        "FIBRE": pipe(60, 1, "Carrier conduit to meet-me room."),
    }})

# ---------------------------------------------------------------- ontology
# ontology.industroml.json is the one the project uses. ontology.json is the same ontology in the legacy form, kept so
# the tests can show both give the same result.
inlets = sorted((k for k in points if k.startswith("INLET")), key=lambda s: (s[6], int(s[7:])))
dump("ontology.industroml.json", {
    "meta": {"format": "IndustroML-Ontology", "version": "0.2", "name": "50 MW AI hall, yard plant",
             "note": "Synthetic. Classes of plant and what each connects to. Multiplicity reads from : to. A relation with "
                     "routed: false is recorded and checked but not drawn as a link or costed. 'kind' is a link kind in "
                     "connections.json; 'kinds' of a class are IndustroML asset kinds, matched to the catalogue's 'kind'."},
    "classes": [
        {"id": "utility", "name": "Utility connection", "where": "external", "points": ["UTILITY-A", "UTILITY-B"], "min": 2},
        {"id": "mv-switchboard", "name": "MV switchboard", "where": "yard", "kinds": ["switchboard"], "labels": ["hv"]},
        {"id": "transformer", "name": "Transformer", "where": "yard", "kinds": ["transformer"]},
        {"id": "generator", "name": "Generator", "where": "yard", "kinds": ["generator"]},
        {"id": "power-train", "name": "Power train", "where": "yard", "kinds": ["ups"], "note": "UPS and LV switchboard module"},
        {"id": "hall-inlet", "name": "Hall busway inlet", "where": "hall", "points": inlets},
        {"id": "dry-cooler", "name": "Dry cooler", "where": "yard", "kinds": ["dry_cooler"]},
        {"id": "fw-pumps", "name": "Facility water pump plant", "where": "yard", "kinds": ["pump"], "labels": ["facility-water"]},
        {"id": "fw-entry", "name": "Facility water entry", "where": "hall", "points": sorted(k for k in points if k.startswith("FW-")),
         "note": "CDU row header"},
        {"id": "chiller", "name": "Chiller", "where": "yard", "kinds": ["chiller"]},
        {"id": "chw-pumps", "name": "Chilled water pump plant", "where": "yard", "kinds": ["pump"], "labels": ["chilled-water"]},
        {"id": "chw-entry", "name": "Chilled water entry", "where": "hall", "points": ["CHW-W", "CHW-E"],
         "note": "air handling for the 10 % of heat left in air"},
        {"id": "fuel-tank", "name": "Bulk fuel tank", "where": "yard", "kinds": ["tank"]},
        {"id": "carrier", "name": "Carrier network", "where": "external", "points": ["CARRIER-1", "CARRIER-2"], "min": 2},
        {"id": "mmr", "name": "Meet-me room", "where": "hall", "points": ["MMR-1", "MMR-2"], "min": 2},
    ],
    "relations": [
        dict(id="mv-incomer", domain="electrical", **{"from": "utility", "to": "mv-switchboard"}, multiplicity="1:1",
             type="cable", medium="ac_hv_3ph", connector="high_voltage", kind="MV", service="MV incomer", to_port="in", to_role="in"),
        dict(id="mv-feeder", domain="electrical", **{"from": "mv-switchboard", "to": "transformer"}, multiplicity="1:N",
             type="cable", medium="ac_hv_3ph", connector="high_voltage", kind="MV", service="MV feeder",
             from_port="out", to_port="mv", from_role="out", to_role="in"),
        dict(id="tx-lv", domain="electrical", **{"from": "transformer", "to": "power-train"}, multiplicity="1:1",
             type="cable", medium="ac_lv_3ph", connector="low_voltage", kind="LV-5000A", service="LV 5,000 A",
             from_port="lv", to_port="tx", from_role="out", to_role="in"),
        dict(id="gen-lv", domain="electrical", **{"from": "generator", "to": "power-train"}, multiplicity="1:1",
             type="cable", medium="ac_lv_3ph", connector="low_voltage", kind="LV-5000A", service="LV 5,000 A standby",
             from_port="lv", to_port="gen", from_role="out", to_role="in"),
        dict(id="pt-inlet", domain="electrical", **{"from": "power-train", "to": "hall-inlet"}, multiplicity="1:1",
             type="cable", medium="ac_lv_3ph", connector="low_voltage", kind="LV-4000A", service="LV 4,000 A",
             from_port="out", from_role="out"),
        dict(id="pt-fw-pumps", domain="electrical", **{"from": "power-train", "to": "fw-pumps"}, multiplicity="N:M",
             type="cable", medium="ac_lv_3ph", connector="low_voltage", service="LV mechanical supply", routed=False,
             note="not routed in this example"),
        dict(id="pt-chw-pumps", domain="electrical", **{"from": "power-train", "to": "chw-pumps"}, multiplicity="N:M",
             type="cable", medium="ac_lv_3ph", connector="low_voltage", service="LV mechanical supply", routed=False,
             note="not routed in this example"),
        dict(id="fw-cooler", domain="mechanical", **{"from": "dry-cooler", "to": "fw-pumps"}, multiplicity="N:1", assign="balanced",
             type="pipe", medium="pipe_welded", connector="fluid", kind="FW-DN150", service="Facility water", size="DN150",
             from_port="pipe", to_port="coolers"),
        dict(id="fw-hall", domain="mechanical", **{"from": "fw-pumps", "to": "fw-entry"}, multiplicity="1:1",
             type="pipe", medium="pipe_welded", connector="fluid", kind="FW-DN350", service="Facility water", size="DN350",
             from_port="out"),
        dict(id="chw-chiller", domain="mechanical", **{"from": "chiller", "to": "chw-pumps"}, multiplicity="N:1", assign="balanced",
             type="pipe", medium="pipe_welded", connector="fluid", kind="CHW-DN250", service="Chilled water", size="DN250",
             from_port="pipe", to_port="chillers"),
        dict(id="chw-hall", domain="mechanical", **{"from": "chw-pumps", "to": "chw-entry"}, multiplicity="1:1",
             type="pipe", medium="pipe_welded", connector="fluid", kind="CHW-DN400", service="Chilled water", size="DN400",
             from_port="out"),
        dict(id="diesel", domain="mechanical", **{"from": "fuel-tank", "to": "generator"}, multiplicity="1:N",
             type="pipe", medium="pipe_welded", connector="fluid", kind="FUEL-DN50", service="Diesel", size="DN50",
             from_port="out", to_port="fuel"),
        dict(id="carrier-fibre", domain="data", **{"from": "carrier", "to": "mmr"}, multiplicity="1:1",
             type="data_link", medium="ethernet_fiber", connector="data", kind="FIBRE", service="Carrier fibre",
             note="two diverse entries"),
    ]})

dump("ontology.json", {
    "_note": "Classes of plant and what each connects to. 'types', 'points' and 'fixed' say which objects of a layout belong to a class. "
             "A relation with a 'kind' is drawn as a link and costed; one without is recorded and checked only. Multiplicity reads from : to.",
    "classes": {
        "Utility connection": {"where": "external", "points": ["UTILITY-A", "UTILITY-B"], "min": 2},
        "MV switchboard": {"where": "yard", "types": ["MVSW"]},
        "Transformer": {"where": "yard", "types": ["TX"]},
        "Generator": {"where": "yard", "types": ["GEN"]},
        "Power train": {"where": "yard", "types": ["PT"], "note": "UPS and LV switchboard module"},
        "Hall busway inlet": {"where": "hall", "points": sorted(k for k in points if k.startswith("INLET"))},
        "Dry cooler": {"where": "yard", "types": ["DC"]},
        "Facility water pump plant": {"where": "yard", "types": ["HTP"]},
        "Facility water entry": {"where": "hall", "points": sorted(k for k in points if k.startswith("FW-")), "note": "CDU row header"},
        "Chiller": {"where": "yard", "types": ["CH"]},
        "Chilled water pump plant": {"where": "yard", "types": ["LTP"]},
        "Chilled water entry": {"where": "hall", "points": ["CHW-W", "CHW-E"], "note": "air handling for the 10 % of heat left in air"},
        "Bulk fuel tank": {"where": "yard", "types": ["FUEL"]},
        "Carrier network": {"where": "external", "points": ["CARRIER-1", "CARRIER-2"], "min": 2},
        "Meet-me room": {"where": "hall", "points": ["MMR-1", "MMR-2"], "min": 2},
    },
    "relations": [
        {"view": "electrical", "from": "Utility connection", "to": "MV switchboard", "multiplicity": "1:1", "service": "MV incomer", "kind": "MV", "to_port": "in"},
        {"view": "electrical", "from": "MV switchboard", "to": "Transformer", "multiplicity": "1:N", "service": "MV feeder", "kind": "MV", "from_port": "out", "to_port": "mv"},
        {"view": "electrical", "from": "Transformer", "to": "Power train", "multiplicity": "1:1", "service": "LV 5,000 A", "kind": "LV-5000A", "from_port": "lv", "to_port": "tx"},
        {"view": "electrical", "from": "Generator", "to": "Power train", "multiplicity": "1:1", "service": "LV 5,000 A standby", "kind": "LV-5000A", "from_port": "lv", "to_port": "gen"},
        {"view": "electrical", "from": "Power train", "to": "Hall busway inlet", "multiplicity": "1:1", "service": "LV 4,000 A", "kind": "LV-4000A", "from_port": "out"},
        {"view": "electrical", "from": "Power train", "to": "Facility water pump plant", "multiplicity": "N:M", "service": "LV mechanical supply", "note": "not routed in this example"},
        {"view": "electrical", "from": "Power train", "to": "Chilled water pump plant", "multiplicity": "N:M", "service": "LV mechanical supply", "note": "not routed in this example"},
        {"view": "mechanical", "from": "Dry cooler", "to": "Facility water pump plant", "multiplicity": "N:1", "assign": "balanced", "service": "Facility water", "size": "DN150", "kind": "FW-DN150", "from_port": "pipe", "to_port": "coolers"},
        {"view": "mechanical", "from": "Facility water pump plant", "to": "Facility water entry", "multiplicity": "1:1", "service": "Facility water", "size": "DN350", "kind": "FW-DN350", "from_port": "out"},
        {"view": "mechanical", "from": "Chiller", "to": "Chilled water pump plant", "multiplicity": "N:1", "assign": "balanced", "service": "Chilled water", "size": "DN250", "kind": "CHW-DN250", "from_port": "pipe", "to_port": "chillers"},
        {"view": "mechanical", "from": "Chilled water pump plant", "to": "Chilled water entry", "multiplicity": "1:1", "service": "Chilled water", "size": "DN400", "kind": "CHW-DN400", "from_port": "out"},
        {"view": "mechanical", "from": "Bulk fuel tank", "to": "Generator", "multiplicity": "1:N", "service": "Diesel", "size": "DN50", "kind": "FUEL-DN50", "from_port": "out", "to_port": "fuel"},
        {"view": "data", "from": "Carrier network", "to": "Meet-me room", "multiplicity": "1:1", "service": "Carrier fibre", "kind": "FIBRE", "note": "two diverse entries"},
    ]})

# ---------------------------------------------------------------- rules
ALL = [{"items": "all", "geom": "plinth"}]
dump("rules.json", {
    "_note": "Every value is invented for the example. None is taken from a standard, a code or a real project.",
    "tolerance": 0, "deck_gap": 0, "grid_mm": 1000,
    "rules": [
        {"id": "G-01", "kind": "must", "type": "no_overlap", "text": "No two objects occupy the same ground"},
        {"id": "G-02", "kind": "must", "type": "inside_boundary", "text": "Every plinth 8,000 inside the fence (perimeter road)", "select": {"items": "all", "geom": "plinth"}, "margin": 8000, "required": 8000},
        {"id": "G-03", "kind": "must", "type": "ontology", "text": "Every relation of the ontology holds at its multiplicity"},
        {"id": "G-04", "kind": "must", "type": "links_routed", "text": "A tray route for every feeder"},
        {"id": "G-05", "kind": "must", "type": "route", "text": "Delivery route main gate to dock 6,000", "from": ["main gate"], "to": ["dock"], "width": 6000},
        {"id": "G-06", "kind": "feasibility", "type": "route", "text": "Perimeter loop from either gate to all four corners 4,000", "from": ["main gate", "north gate"], "to": ["NW", "NE", "SW", "SE"], "width": 4000},
        {"id": "G-07", "kind": "feasibility", "type": "clearance", "text": "Oil transformer to hall 6,000", "a": {"tag": "oil"}, "b": {"building": True}, "min": 6000},
        {"id": "G-08", "kind": "feasibility", "type": "clearance", "text": "Oil transformer to generator 4,000", "a": {"tag": "oil"}, "b": {"tag": "gen"}, "min": 4000},
        {"id": "G-09", "kind": "feasibility", "type": "clearance", "text": "Generator to hall 10,000", "a": {"tag": "gen"}, "b": {"building": True}, "min": 10000},
        {"id": "G-10", "kind": "feasibility", "type": "clearance", "text": "Bulk fuel tank to hall and to oil transformer 15,000", "a": {"tag": "fuel"}, "b": [{"building": True}, {"tag": "oil"}], "min": 15000},
        {"id": "G-11", "kind": "feasibility", "type": "clearance", "text": "Dry cooler and chiller to hall 6,000", "a": [{"tag": "cooler"}, {"tag": "chiller"}], "b": {"building": True}, "min": 6000},
        {"id": "G-12", "kind": "feasibility", "type": "clearance", "text": "Dry cooler and chiller to generator 12,000", "a": [{"tag": "cooler"}, {"tag": "chiller"}], "b": {"tag": "gen"}, "min": 12000},
        {"id": "G-13", "kind": "feasibility", "type": "clearance", "text": "Service access 1,200 between any two plinths", "a": ALL, "b": ALL, "min": 1200},
        {"id": "G-14", "kind": "feasibility", "type": "opening_zone", "text": "20,000 clear in front of the dock", "opening_tag": "dock", "depth": 20000, "obstacles": ALL, "required": 20000},
    ]})

# ---------------------------------------------------------------- layouts and the search template
def yard(pt_off, tx_off, tx_dx, gen_off, gen_dx):
    """Electrical yard: for each lineup, centre distances from the wall and sideways offsets from the column line."""
    items = {}
    for side, wall, s, rot in SIDES:
        for i, x in enumerate(COLS):
            n = f"{side}{i + 1}"
            y = lambda off: off if isinstance(off, str) else wall + s * off
            ex = lambda base, off: f"={base} + ({off[1:]})" if isinstance(off, str) else base + off
            ey = lambda off: f"={wall} + {s} * ({off[1:]})" if isinstance(off, str) else wall + s * off
            items[f"PT-{n}"] = {"type": "PT", "x": x, "y": ey(pt_off), "rot": rot}
            items[f"TX-{n}"] = {"type": "TX", "x": ex(x, tx_dx), "y": ey(tx_off), "rot": 0}
            items[f"GEN-{n}"] = {"type": "GEN", "x": ex(x, gen_dx), "y": ey(gen_off), "rot": rot}
    return items


def cooling(ht_off, dc_off):
    """Six groups of six dry coolers, three at each end wall, and a pump plant for each group."""
    items = {}
    for end, wall, s in (("W", 75 * M, -1), ("E", 255 * M, 1)):
        for g, yc in enumerate((95, 115, 135)):
            n = f"{end}{g + 1}"
            ex = lambda off: f"={wall} + {s} * ({off[1:]})" if isinstance(off, str) else wall + s * off
            items[f"HTP-{n}"] = {"type": "HTP", "x": ex(ht_off), "y": yc * M, "rot": 90 if s < 0 else 270, "group": n}
            for c in range(2):
                for r_ in range(3):
                    off = f"=({dc_off[1:]}) + {6000 + 14000 * c}" if isinstance(dc_off, str) else dc_off + 6000 + 14000 * c
                    items[f"DC-{n}-{c * 3 + r_ + 1}"] = {"type": "DC", "x": ex(off), "y": yc * M + (r_ - 1) * 3600, "rot": 180 if s < 0 else 0, "group": n}
    return items


FIXED_PLANT = {
    "MVSW-A": {"type": "MVSW", "x": 290 * M, "y": 200 * M, "rot": 0}, "MVSW-B": {"type": "MVSW", "x": 275 * M, "y": 25 * M, "rot": 0},
    "CH-1": {"type": "CH", "x": 40 * M, "y": 160 * M, "rot": 0}, "CH-2": {"type": "CH", "x": 40 * M, "y": 165 * M, "rot": 0},
    "LTP-1": {"type": "LTP", "x": 62 * M, "y": 160 * M, "rot": 0},
    "CH-3": {"type": "CH", "x": 290 * M, "y": 70 * M, "rot": 180}, "CH-4": {"type": "CH", "x": 290 * M, "y": 65 * M, "rot": 180},
    "LTP-2": {"type": "LTP", "x": 268 * M, "y": 70 * M, "rot": 180},
    "FUEL-N": {"type": "FUEL", "x": 245 * M, "y": 190 * M, "rot": 90}, "FUEL-S": {"type": "FUEL", "x": 55 * M, "y": 40 * M, "rot": 90},
}


def layout(name, note, yard_items, cooling_items):
    return {"name": name, "_note": note, "items": dict(yard_items, **cooling_items, **FIXED_PLANT), "zones": [], "walls": []}


dump("layout-A-rows.json", layout("A-rows", "Transformers in one row 35 m from the hall and generators in a second row 55 m out, on each side.",
                                   yard(10300, 35000, 0, 55000, 0), cooling(8000, 14000)))
dump("layout-B-inline.json", layout("B-inline", "Each lineup close-coupled in a line: power train, transformer, generator.",
                                     yard(10300, 21300, 0, 33800, 0), cooling(8000, 14000)))
B = layout("C-search", "Search result", yard("=pt", "=tx", "=txd", "=gen", "=gend"), cooling("=htp", "=dc"))
dump("search.json", {
    "name": "C-search",
    "_note": "One set of variables for all 24 lineups and one for all six cooling groups. Start point is layout B.",
    "variables": {
        "pt": {"min": 9300, "max": 20300, "step": 500, "start": 10300},
        "tx": {"min": 8000, "max": 40000, "step": 500, "start": 21300},
        "txd": {"min": -6000, "max": 6000, "step": 500, "start": 0},
        "gen": {"min": 16800, "max": 60000, "step": 500, "start": 33800},
        "gend": {"min": -6000, "max": 6000, "step": 500, "start": 0},
        "htp": {"min": 3500, "max": 12000, "step": 500, "start": 8000},
        "dc": {"min": 6000, "max": 25000, "step": 500, "start": 14000},
    },
    "derived": {}, "require": ["=dc - htp >= 3250"],
    "penalty": {"per_rule": 1000000, "per_mm": 100}, "temperature": 0.03, "layout": B})

dump("project.json", {"site": "site.json", "catalogue": "catalogue.json", "rules": "rules.json", "connections": "connections.json",
                      "ontology": "ontology.industroml.json", "layout": "layout-B-inline.json", "search": "search.json", "out": "out"})
it_mw = RACKS * RACK_KW / 1000
print(f"{RACKS} racks x {RACK_KW} kW = {it_mw:.2f} MW IT; liquid {it_mw * LIQUID:.2f} MW, air {it_mw * (1 - LIQUID):.2f} MW")
