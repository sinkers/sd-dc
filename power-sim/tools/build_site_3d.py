#!/usr/bin/env python3
"""Build a 3D site model from a live site graph and its layout plan: a JSON hierarchy for the three.js viewer,
and (with FreeCAD) an FCStd model, a STEP file and a GLB.

    python3 power-sim/tools/build_site_3d.py \
        --graph power-sim/model/dtpower/data/site/rd110_40mw.json \
        --out   power-sim/model/dtpower/data/site/rd110_40mw.model3d \
        [--plan <graph>.plan.json] [--spec site.model3d.spec.json] [--freecad freecadcmd | --no-freecad]

Inputs
- The plan (tools/build_site_plan.py): nested areas with rectangles in metres, down to single assets and rack
  entries. Every x, y here comes from it; nothing about a particular site is in this file.
- The graph: rack entries (a lumped entry stands for `count` identical racks) and asset kinds.
- An optional spec, per site, for what the plan cannot say: building shells and their heights, per-kind
  heights, heights of plain areas (tanks, offices), each with its source:

    {"heights": {"<kind>": {"h": m, "src": "..."}},
     "shells":  [{"area": <area id>, "id", "label", "x0", "x1", "y0", "y1" (m, in the area), "h", "src"}],
     "areas":   {"<area id>": {"h": m, "src": "..."}},
     "basis":   "..."}

  Without a spec, an area whose label says "hall" and that holds racks gets a shell of DEFAULT_SHELL_H.

Output (<out>/model3d.json, schema dtpower/model3d@1)
    node = {"id", "label", "kind", "box": [x, y, z, w, d, h], "children"?, "asset"?, "rack"?, "count"?,
            "units"?: [[x, y, w, d], ...] (one per real rack of a rack entry), "roof"?: true, "note"?, "title"?}
    Metres, absolute. x east and y south as on the plan (y grows down the drawing), z up.
    Rack entries are expanded into one unit per real rack, laid out in rows inside the entry's rectangle
    (an arrangement, not surveyed). Trays and GPUs are not modelled here: the viewer draws them on demand
    from the rack spec and the live rack.

FreeCAD (headless freecadcmd, 1.x): the same hierarchy as App groups of Part boxes, labelled with the ids;
saved as site.FCStd, exported as site.step and site.glb (tessellated; glTF carries the names, not colours).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

DEFAULT_SHELL_H = 6.0
# Heights in metres by asset kind. Estimates unless a source says otherwise; a site spec overrides them.
HEIGHTS = {
    "rack": (2.236, "NVIDIA GB200/GB300 NVL72 MGX rack: 600 W x 1068 D x 2236 H mm (published)"),
    "support": (2.2, "estimate: 42-48U network and storage racks"),
    "ups": (2.2, "estimate: UPS cabinet lineup"),
    "generator": (3.0, "estimate: containerised generator"),
    "transformer": (3.0, "estimate"),
    "switchboard": (2.4, "estimate: switchboard lineup or switchroom"),
    "utility_supply": (12.0, "estimate: line entry gantry"),
    "dry_cooler": (2.9, "estimate"),
    "chiller": (2.6, "estimate: packaged air-cooled chiller"),
    "pump": (1.5, "estimate: pump skid"),
    "cdu": (2.2, "estimate: in-row coolant distribution unit"),
    "crah": (3.0, "estimate: fan wall"),
}
AREA_H = (4.0, "estimate: plain building or structure")
# Largest footprint an asset of a kind takes in its plan cell (w, d in m). The plan's cells for site-level
# assets are schematic bays, larger than the kit; the kit sits in the middle of a pad drawn at the cell size.
MAX_FOOT = {"transformer": (12.0, 8.0), "switchboard": (24.0, 6.0), "utility_supply": (3.0, 3.0),
            "generator": (12.2, 2.5)}
RACK_W, RACK_D, AISLE = 0.6, 1.068, 1.2


def rack_units(x: float, y: float, w: float, d: float, n: int) -> list[list[float]]:
    """n racks in rows inside a rectangle: rows along its long side, aisles between rows."""
    if n <= 1:
        return [[round(x, 3), round(y, 3), round(w, 3), round(d, 3)]]
    along_x = w >= d
    L, S = (w, d) if along_x else (d, w)
    per_max = max(1, int((L - 0.2) // RACK_W))
    rows = math.ceil(n / per_max)
    per = math.ceil(n / rows)
    pitch = RACK_D + AISLE if rows == 1 or rows * RACK_D + (rows - 1) * AISLE <= S else max(RACK_D, S / rows)
    span_s = RACK_D + (rows - 1) * pitch
    out = []
    for i in range(n):
        r, c = divmod(i, per)
        a = (L - per * RACK_W) / 2 + c * RACK_W
        b = (S - span_s) / 2 + r * pitch
        out.append([round(x + a, 3), round(y + b, 3), RACK_W, RACK_D] if along_x
                   else [round(x + b, 3), round(y + a, 3), RACK_D, RACK_W])
    return out


def build(graph: dict, plan: dict, spec: dict) -> dict:
    counts = {r["id"]: r.get("count", 1) for r in graph.get("racks", [])}
    heights = {k: {"h": v[0], "src": v[1]} for k, v in HEIGHTS.items()}
    heights.update(spec.get("heights", {}))
    area_h = spec.get("areas", {})
    shells_by_area: dict = {}
    for s in spec.get("shells", []):
        shells_by_area.setdefault(s["area"], []).append(s)
    shells: list = []     # absolute shell boxes, for roof placement

    def hall_like(a: dict) -> bool:
        return "hall" in a.get("label", "").lower() and any(c.get("kind") == "rack" for c in a.get("children", []))

    def walk(n: dict, ox: float, oy: float) -> dict:
        x, y, w, d = ox + n["x"], oy + n["y"], n["w"], n["h"]
        kind = n["kind"]
        out = {"id": n["id"], "label": n.get("label", n["id"]), "kind": kind}
        for k in ("asset", "rack", "note", "title"):
            if n.get(k):
                out[k] = n[k]
        if kind == "area":
            kids = n.get("children", [])
            out["box"] = [x, y, 0.0, w, d, 0.0]
            if not kids:                                  # a plain structure: tanks, offices
                h = area_h.get(n["id"], {}).get("h", AREA_H[0])
                out["kind"] = "structure"
                out["box"][5] = h
                out["h_src"] = area_h.get(n["id"], {}).get("src", AREA_H[1])
                return out
            sh = shells_by_area.get(n["id"], [])
            if not sh and not spec.get("shells") and hall_like(n):
                sh = [{"id": f"{n['id']}-SHELL", "label": f"{n.get('label', n['id'])} building", "x0": 0, "x1": w,
                       "y0": 0, "y1": d, "h": DEFAULT_SHELL_H, "src": f"estimate: {DEFAULT_SHELL_H} m"}]
            ch = []
            for s in sh:
                b = [x + s.get("x0", 0), y + s.get("y0", 0), 0.0, s.get("x1", w) - s.get("x0", 0),
                     s.get("y1", d) - s.get("y0", 0), s["h"]]
                shells.append(b)
                ch.append({"id": s["id"], "label": s.get("label", s["id"]), "kind": "shell", "box": b,
                           "h_src": s.get("src", "")})
            ch += [walk(c, x, y) for c in kids]
            out["children"] = ch
            return out
        hk = heights.get(kind, {"h": 2.0, "src": "estimate"})
        out["h_src"] = hk["src"]
        if kind == "rack":
            cnt = counts.get(n.get("rack"), 1)
            out["count"] = cnt
            out["units"] = rack_units(x, y, w, d, cnt)
            out["box"] = [x, y, 0.0, w, d, hk["h"]]
            return out
        mw, md = MAX_FOOT.get(kind, (w, d))
        ew, ed = min(w, mw), min(d, md)
        if (ew, ed) != (w, d):
            out["pad"] = [x, y, w, d]
        out["box"] = [x + (w - ew) / 2, y + (d - ed) / 2, 0.0, ew, ed, hk["h"]]
        if "roof" in (n.get("title") or "").lower():
            out["roof"] = True
        return out

    root = walk(plan["root"], 0.0, 0.0)

    def place_roof(n: dict) -> None:
        if n.get("roof"):
            b = n["box"]
            cx, cy = b[0] + b[3] / 2, b[1] + b[4] / 2
            top = max((s[5] for s in shells if s[0] <= cx <= s[0] + s[3] and s[1] <= cy <= s[1] + s[4]), default=0.0)
            b[2] = top
        for c in n.get("children", []):
            place_roof(c)

    place_roof(root)

    def extent(n: dict) -> None:
        if n["kind"] == "area":
            for c in n.get("children", []):
                extent(c)
            n["box"][5] = max([c["box"][2] + c["box"][5] for c in n.get("children", [])] or [0.0])

    extent(root)

    def tidy(n: dict) -> None:
        n["box"] = [round(v, 3) for v in n["box"]]
        for c in n.get("children", []):
            tidy(c)

    tidy(root)
    n_units = sum(r.get("count", 1) for r in graph.get("racks", []))
    return {"schema": "dtpower/model3d@1",
            "basis": spec.get("basis", "Extruded from the schematic layout plan: positions from the plan, heights "
                                       "by kind (estimates unless sourced). Not surveyed."),
            "plan_basis": plan.get("basis"), "source": graph.get("source", {}),
            "units": "m", "axes": "x east, y south (plan y, down the drawing), z up",
            "racks": n_units, "heights": heights, "root": root}


FREECAD_SCRIPT = r'''
import json, os
import FreeCAD as App, Part, Import
M = json.load(open(os.environ["M3D_JSON"]))
OUT = os.environ["M3D_OUT"]
doc = App.newDocument("site")
MM = 1000.0
solids = []

def box(name, label, x, y, z, w, d, h, group):
    if w <= 0 or d <= 0 or h <= 0:
        return
    b = doc.addObject("Part::Box", name)
    b.Label = label
    b.Length, b.Width, b.Height = w * MM, d * MM, h * MM
    # plan y grows south; FreeCAD y grows north: mirror so the model reads as the plan from above
    b.Placement.Base = App.Vector(x * MM, -(y + d) * MM, z * MM)
    group.addObject(b)
    solids.append(b)

def shell(n, group):
    x, y, z, w, d, h = n["box"]
    t = 0.3
    g = doc.addObject("App::DocumentObjectGroup", "g")
    g.Label = n["id"]
    group.addObject(g)
    box("w", n["id"] + "-N", x, y, 0, w, t, h, g)
    box("w", n["id"] + "-S", x, y + d - t, 0, w, t, h, g)
    box("w", n["id"] + "-W", x, y + t, 0, t, d - 2 * t, h, g)
    box("w", n["id"] + "-E", x + w - t, y + t, 0, t, d - 2 * t, h, g)
    box("r", n["id"] + "-ROOF", x, y, h - t, w, d, t, g)

def walk(n, parent):
    k = n["kind"]
    if k == "area":
        g = doc.addObject("App::DocumentObjectGroup", "g")
        g.Label = n["id"]
        if parent is not None:
            parent.addObject(g)
        for c in n.get("children", []):
            walk(c, g)
        return g
    if k == "shell":
        return shell(n, parent)
    if k == "rack":
        g = doc.addObject("App::DocumentObjectGroup", "g")
        g.Label = n["id"]
        parent.addObject(g)
        h = n["box"][5]
        for i, u in enumerate(n["units"]):
            box("rk", f'{n["id"]}#{i + 1}', u[0], u[1], 0, u[2], u[3], h, g)
        return g
    if n.get("pad"):
        p = n["pad"]
        box("pad", n["id"] + "-PAD", p[0], p[1], 0, p[2], p[3], 0.15, parent)
    x, y, z, w, d, h = n["box"]
    box("b", n["id"], x, y, z, w, d, h, parent)

root = walk(M["root"], None)
doc.recompute()
for s in solids:
    s.Shape.tessellate(50.0)
doc.saveAs(os.path.join(OUT, "site.FCStd"))
Import.export([root], os.path.join(OUT, "site.step"))
Import.export([root], os.path.join(OUT, "site.glb"))
print("FREECAD_OK", len(solids))
'''


def run_freecad(exe: str, model_json: Path, out: Path) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
        fh.write(FREECAD_SCRIPT)
        script = fh.name
    env = dict(os.environ, M3D_JSON=str(model_json), M3D_OUT=str(out.resolve()))
    r = subprocess.run([exe, "-c", f"exec(open({script!r}).read())"], env=env, capture_output=True, text=True,
                       timeout=1800)
    os.unlink(script)
    tail = (r.stdout + r.stderr)[-2000:]
    if "FREECAD_OK" not in r.stdout + r.stderr or not (out / "site.glb").exists():
        raise SystemExit(f"FreeCAD build failed:\n{tail}")
    print([ln for ln in (r.stdout + r.stderr).splitlines() if "FREECAD_OK" in ln][0].replace("FREECAD_OK", "FreeCAD solids:"))


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--graph", required=True)
    a.add_argument("--plan")
    a.add_argument("--spec")
    a.add_argument("--out", required=True)
    a.add_argument("--freecad", default="freecadcmd", help="FreeCAD command-line executable")
    a.add_argument("--no-freecad", action="store_true")
    o = a.parse_args()
    g = Path(o.graph)
    plan = json.loads(Path(o.plan or g.with_name(g.stem + ".plan.json")).read_text())
    spec = json.loads(Path(o.spec).read_text()) if o.spec else {}
    m = build(json.loads(g.read_text()), plan, spec)
    out = Path(o.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "model3d.json").write_text(json.dumps(m, separators=(",", ":")) + "\n")
    print(f"{out / 'model3d.json'}: {m['racks']} racks")
    if not o.no_freecad:
        run_freecad(o.freecad, out / "model3d.json", out)
        for f in ("site.FCStd", "site.step", "site.glb"):
            print(f"  {f}: {(out / f).stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
