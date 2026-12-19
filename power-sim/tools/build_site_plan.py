#!/usr/bin/env python3
"""Build a schematic block layout (a "plan") from a live site graph.

    python3 power-sim/tools/build_site_plan.py \
        --graph power-sim/model/dtpower/data/site/rd110_40mw.json \
        --out   power-sim/model/dtpower/data/site/rd110_40mw.plan.json

The plan is what viewer/ui/siteplan.js draws: nested areas, each with a
rectangle in metres and its children, down to single assets and racks.

    {"schema": "dtpower/plan@1", "basis": "...", "root": {area}}
    area  = {"id", "label", "kind": "area", "x", "y", "w", "h", "children": [area | item], "note"?}
    Every x, y is relative to the parent area's top-left corner, in metres.
    item  = {"id", "label", "kind": <asset kind> | "rack" | "support", "x", "y", "w", "h",
             "asset": <graph node id>? , "rack": <rack id>?}

How it is laid out (schematic, not a site plan; the drawing says so):

- Site: the intake (assets with no block) across the top, then one area per
  block on a grid, two blocks to a row.
- Block: three areas side by side. Power and UPS (the block's IT-room
  transformers, generators, switchboards and UPS, one column per lineup, the
  column taken from the id's lineup letter); IT hall (the AI racks at their
  dcforge positions, the network and storage rows beside them, CDUs along one
  wall and fan walls along another); Mechanical (the mechanical sheet's plant,
  one row per kind).
- Hall interiors use the real rack coordinates; every other position is
  generated. Breakers, busbar sections and loads are left out: the SLD shows them.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

SKIP = {"mccb_breaker", "acb_breaker", "breaker", "busbar_section", "load"}
POWER_ORDER = ["transformer", "generator", "switchboard:main", "ups", "switchboard:critical"]
MECH_ORDER = ["chiller", "transformer", "generator", "switchboard", "ups", "pump"]
KIND_LABEL = {"chiller": "Chillers", "transformer": "Transformers", "generator": "Generators",
              "switchboard": "Switchboards", "ups": "UPS", "pump": "Pumps", "cdu": "CDUs", "crah": "Fan walls"}


def lineup(node_id: str) -> str | None:
    """The lineup letter at the end of an id: B1-UPS-2C -> C, B1-TX-A -> A."""
    m = re.search(r"(?:-|\d)([A-D])$", node_id)
    return m.group(1) if m else None


ABBREV = [("CHILLED-WATER-PUMPS", "CHW-PUMPS"), ("CRITICAL-SWBD", "CRIT-SWBD"), ("IT-MAIN-", "MAIN-"), ("IT-CRIT", "CRIT"),
          ("MECH-", "M-")]


def short(node_id: str, block: int | None) -> str:
    """A label short enough to sit in its box: block prefix off, long words abbreviated (the id stays whole)."""
    s = node_id[len(f"B{block}-"):] if block and node_id.startswith(f"B{block}-") else node_id
    for a, b in ABBREV:
        s = s.replace(a, b)
    return s


def item(n: dict, x: float, y: float, w: float, h: float) -> dict:
    return {"id": n["id"], "label": short(n["id"], n.get("block")), "kind": n["kind"], "asset": n["id"],
            "x": round(x, 2), "y": round(y, 2), "w": w, "h": h}


def grid(nodes: list, x0: float, y0: float, cols: int, w: float, h: float, gap: float = 0.6) -> list:
    return [item(n, x0 + (i % cols) * (w + gap), y0 + (i // cols) * (h + gap), w, h) for i, n in enumerate(nodes)]


def power_area(block: int, nodes: list, x: float, y: float) -> dict:
    cols = sorted({lineup(n["id"]) for n in nodes if lineup(n["id"])})
    rows = defaultdict(lambda: defaultdict(list))
    for n in nodes:
        k = n["kind"]
        if k == "switchboard":
            k = "switchboard:critical" if "CRITICAL" in n["id"] else "switchboard:main"
        rows[k][lineup(n["id"]) or "-"].append(n)
    cw, ch, gap = 5.0, 2.4, 0.6
    children, cy = [], 2.0
    for k in POWER_ORDER:
        if k not in rows:
            continue
        depth = max(len(v) for v in rows[k].values())
        for ci, col in enumerate(cols):
            for j, n in enumerate(sorted(rows[k].get(col, []), key=lambda n: n["id"])):
                children.append(item(n, 1.0 + ci * (cw + gap), cy + j * (ch + gap), cw, ch))
        cy += depth * (ch + gap) + 0.6
    w = 2.0 + len(cols) * (cw + gap)
    return {"id": f"B{block}-POWER", "label": "Power and UPS", "kind": "area", "x": x, "y": y, "w": round(w, 2),
            "h": round(cy + 0.8, 2), "children": children,
            "note": "One column per lineup (" + ", ".join(cols) + "): transformer, generator, main switchboard, UPS, critical switchboard."}


def hall_area(block: int, racks: list, support: list, cdus: list, fws: list, x: float, y: float) -> dict:
    xs = sorted({r["x_mm"] for r in racks})
    pitch = (xs[-1] - xs[0]) / max(1, len(xs) - 1) / 1000 if len(xs) > 1 else 2.4
    x_off, y_off = min(r["x_mm"] for r in racks) / 1000, min(r["y_mm"] for r in racks) / 1000
    margin = 3.0
    children = [{"id": r["id"], "label": r["id"].removeprefix(f"{r['hall']}-"), "kind": "rack", "rack": r["id"],
                 "x": round(margin + r["x_mm"] / 1000 - x_off, 2), "y": round(margin + r["y_mm"] / 1000 - y_off, 2),
                 "w": 0.6, "h": 1.2} for r in racks]   # rack centre to corner, as the floor view draws it
    for c in children:
        c["x"], c["y"] = round(c["x"] - 0.3, 2), round(c["y"] - 0.6, 2)
    ai_w = (xs[-1] - xs[0]) / 1000 + 0.6
    srows = sorted({s["row"] for s in support})
    for s in support:
        ci = srows.index(s["row"])
        children.append({"id": s["id"], "label": s["id"].removeprefix(f"{s['hall']}-"), "kind": "support",
                         "x": round(margin - 0.3 + ai_w + pitch * (ci + 1), 2),
                         "y": round(margin - 0.6 + (s["position"] - 1) * 1.3, 2), "w": 0.6, "h": 1.2,
                         "title": s["title"]})
    ys = [c["y"] + c["h"] for c in children]
    w = max(margin + ai_w + pitch * (len(srows) + 1) + margin, 2 * margin + 9 * 2.0)
    h = max(ys) + margin + 2.6
    children += grid(sorted(cdus, key=lambda n: n["id"]), margin, h - 2.4, 9, 1.6, 1.6, 0.4)
    children += [item(n, w - 2.2, margin + i * 2.4, 1.6, 2.0) for i, n in enumerate(sorted(fws, key=lambda n: n["id"]))]
    return {"id": f"B{block}-HALL", "label": f"IT hall H{block}", "kind": "area", "x": x, "y": y, "w": round(w, 2),
            "h": round(h + 0.2, 2), "children": children,
            "note": "AI racks at their dcforge positions; network and storage rows beside them; CDUs along the south wall, fan walls along the east wall."}


def mech_area(block: int, nodes: list, x: float, y: float) -> dict:
    by = defaultdict(list)
    for n in nodes:
        by[n["kind"]].append(n)
    children, cy, wmax = [], 2.0, 0.0
    for k in MECH_ORDER + sorted(set(by) - set(MECH_ORDER)):
        ns = sorted(by.get(k, []), key=lambda n: n["id"])
        if not ns:
            continue
        w, h = (4.0, 2.4) if k == "chiller" else (3.6, 2.0)
        cols = 4
        children += grid(ns, 1.0, cy, cols, w, h)
        rows = (len(ns) + cols - 1) // cols
        cy += rows * (h + 0.6) + 0.6
        wmax = max(wmax, 1.0 + min(cols, len(ns)) * (w + 0.6))
    return {"id": f"B{block}-MECH", "label": "Mechanical", "kind": "area", "x": x, "y": y, "w": round(wmax + 1.0, 2),
            "h": round(cy + 0.8, 2), "children": children, "note": "Chillers, mechanical transformers, generators, switchboards, UPS and pumps."}


def shift(a: dict, dx: float, dy: float) -> dict:
    a["x"], a["y"] = round(a["x"] + dx, 2), round(a["y"] + dy, 2)
    return a


def build(g: dict) -> dict:
    nodes = [n for n in g["nodes"] if n["kind"] not in SKIP]
    blocks = sorted({n["block"] for n in nodes if n.get("block")})
    areas = []
    for b in blocks:
        bn = [n for n in nodes if n.get("block") == b]
        it = [n for n in bn if "MECH" not in (n.get("sheet") or "")]
        power = [n for n in it if n["kind"] in ("transformer", "generator", "switchboard", "ups")]
        cdus = [n for n in it if n["kind"] == "cdu"]
        fws = [n for n in it if n["kind"] == "crah"]
        mech = [n for n in bn if "MECH" in (n.get("sheet") or "")]
        racks = [r for r in g["racks"] if r["block"] == b]
        support = [s for s in g["support"] if s["block"] == b]
        p = power_area(b, power, 1.5, 4.0)
        hl = hall_area(b, racks, support, cdus, fws, p["x"] + p["w"] + 1.5, 4.0)
        m = mech_area(b, mech, hl["x"] + hl["w"] + 1.5, 4.0)
        h = max(p["h"], hl["h"], m["h"]) + 5.5
        hall = racks[0]["hall"] if racks else ""
        areas.append({"id": f"B{b}", "label": f"Block {b}" + (f" · hall {hall}" if hall else ""), "kind": "area",
                      "x": 0, "y": 0, "w": round(m["x"] + m["w"] + 1.5, 2), "h": round(h, 2), "children": [p, hl, m],
                      "block": b, "hall": hall})
    bw = max(a["w"] for a in areas)
    bh = max(a["h"] for a in areas)
    intake = [n for n in nodes if not n.get("block")]
    order = {"utility_supply": 0, "transformer": 1, "switchboard": 2}
    cols = sorted({n["id"][-1] for n in intake})
    ich = []
    for ci, col in enumerate(cols):
        for j, n in enumerate(sorted([n for n in intake if n["id"].endswith(col)], key=lambda n: order.get(n["kind"], 9))):
            ich.append(item(n, 2.0 + j * 9.0 + ci * 30.0, 4.0, 8.0, 4.0))
    intake_area = {"id": "INTAKE", "label": "Grid intake", "kind": "area", "x": 2.0, "y": 2.0,
                   "w": round(4.0 + len(cols) * 30.0, 2), "h": 10.0, "children": ich,
                   "note": "Utility supplies, HV transformers and MV switchboards, one train per supply."}
    gap = 4.0
    for i, a in enumerate(areas):
        shift(a, 2.0 + (i % 2) * (bw + gap), intake_area["y"] + intake_area["h"] + gap + (i // 2) * (bh + gap))
        a["w"], a["h"] = bw, bh
    rows = (len(areas) + 1) // 2
    root = {"id": "SITE", "label": "Site", "kind": "area", "x": 0, "y": 0,
            "w": round(4.0 + 2 * bw + gap, 2), "h": round(intake_area["y"] + intake_area["h"] + gap + rows * (bh + gap), 2),
            "children": [intake_area] + areas}
    return {"schema": "dtpower/plan@1",
            "basis": "Schematic block layout generated from the site's electrical model; hall interiors at the dcforge "
                     "rack positions. Not a site plan: positions outside the halls are arranged, not surveyed.",
            "source": g.get("source", {}), "root": root}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    plan = build(json.loads(Path(a.graph).read_text()))
    Path(a.out).write_text(json.dumps(plan, separators=(",", ":")) + "\n")
    n = sum(1 for _ in walk(plan["root"]))
    print(f"{a.out}: {n} elements")
    return 0


def walk(a):
    yield a
    for c in a.get("children", []):
        yield from walk(c)


if __name__ == "__main__":
    raise SystemExit(main())
