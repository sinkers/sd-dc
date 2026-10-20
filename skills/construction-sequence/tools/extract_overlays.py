#!/usr/bin/env freecadcmd
"""Pull the model's 2D linework into overlays.json for the construction view.

    OVERLAY_ARGS='{"fcstd": "site.FCStd", "out": "overlays.json"}' freecadcmd extract_overlays.py

model-review's export takes solids only, which is right for a review model. A
construction sequence also needs the lines a planner draws: crane set-ups and
lift radii, trench centrelines, laydown pads, haul routes, no-go zones, the
fence and the boundary. Those are wires in FreeCAD (Draft lines, circles,
rectangles with no face), so this walks the same visible set and writes each
wire-only object as polylines in world coordinates, millimetres, z up.

Visibility and placement come from model-review's helpers (`fcstd_gui.py`), so
"shown" means what FreeCAD shows and a wire inside an `App::Part` lands where
FreeCAD draws it. Options travel in OVERLAY_ARGS because freecadcmd treats stray
arguments as documents to open:

    fcstd        source model
    out          destination JSON
    show         group labels to export as shown whatever the saved view says
    footprints   label regexes: solids whose top-face outline to write as well,
                 as closed polylines marked "footprint" (hardstands the
                 delivery checks keep the forklift on)
    deflection   chord tolerance for curves, mm (default 100)
    model_review path to model-review (default: ../../../model-review)
"""

import json
import os
import re
import sys
import time

import FreeCAD

HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = json.loads(os.environ.get("OVERLAY_ARGS", "{}"))
sys.path.insert(0, os.path.abspath(ARGS.get(
    "model_review", os.path.join(HERE, "..", "..", "..", "model-review"))))
from fcstd_gui import (DEFAULT_COLOUR, ancestor_placement,  # noqa: E402
                        apply_container_visibility, parent_map, read_gui_state,
                        say, tree_paths, world_shape)

DATUM_TYPES = {"App::Plane", "App::Line", "App::Origin", "PartDesign::Plane",
               "PartDesign::Line", "PartDesign::Point"}


def polylines(shape, deflection):
    """Each edge as a list of [x, y, z] points, mm."""
    out = []
    for edge in shape.Edges:
        try:
            pts = edge.discretize(Deflection=deflection)
        except Exception:
            pts = [v.Point for v in edge.Vertexes]
        if len(pts) >= 2:
            out.append([[round(p.x, 1), round(p.y, 1), round(p.z, 1)] for p in pts])
    return out


def footprint(obj, shape, parents, paths, colour):
    """A solid's upward faces at its top, as closed outlines."""
    world = world_shape(obj, ancestor_placement(obj, parents))
    top = world.BoundBox.ZMax
    lines = []
    for f in world.Faces:
        try:
            up = f.normalAt(0, 0).z > 0.99
        except Exception:
            continue
        if up and abs(f.BoundBox.ZMax - top) < 1:
            for w in f.Wires:
                pts = [[round(v.Point.x, 1), round(v.Point.y, 1), round(top, 1)]
                       for v in w.OrderedVertexes]
                lines.append(pts + pts[:1])
    b = world.BoundBox
    return {"name": obj.Name + ":footprint", "solid": obj.Name, "footprint": True,
            "label": obj.Label, "path": paths.get(obj.Name, []),
            "colour": [round(c, 3) for c in colour[:3]],
            "bbox": [round(v, 1) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)],
            "lines": lines}


def main():
    if not ARGS.get("fcstd") or not ARGS.get("out"):
        raise SystemExit(__doc__)
    started = time.time()
    state = read_gui_state(ARGS["fcstd"])
    doc = FreeCAD.openDocument(ARGS["fcstd"])
    for label in ARGS.get("show", []):
        stack = list(doc.getObjectsByLabel(label))
        while stack:
            obj = stack.pop()
            _, colour = state.get(obj.Name, (True, DEFAULT_COLOUR))
            state[obj.Name] = (True, colour)
            stack.extend(getattr(obj, "Group", []) or [])
    apply_container_visibility(doc, state)
    paths, parents = tree_paths(doc), parent_map(doc)
    deflection = float(ARGS.get("deflection", 100.0))

    footprints = [re.compile(r) for r in ARGS.get("footprints", [])]
    items = []
    for obj in doc.Objects:
        visible, colour = state.get(obj.Name, (True, DEFAULT_COLOUR))
        if not visible or obj.TypeId in DATUM_TYPES:
            continue
        if "Group" in obj.PropertiesList:
            continue                      # a group's shape restates its children
        shape = getattr(obj, "Shape", None)
        if footprints and shape is not None and not shape.isNull() and shape.Faces \
                and any(r.search(obj.Label) for r in footprints):
            items.append(footprint(obj, shape, parents, paths, colour))
            continue
        if shape is None or shape.isNull() or shape.Faces or not shape.Edges:
            continue                      # solids are model-review's job
        try:
            world = world_shape(obj, ancestor_placement(obj, parents))
            lines = polylines(world, deflection)
        except Exception as exc:          # one bad wire must not lose the rest
            say("skip %s: %s" % (obj.Label, str(exc)[:80]))
            continue
        if not lines:
            continue
        b = world.BoundBox
        items.append({
            "name": obj.Name, "label": obj.Label, "path": paths.get(obj.Name, []),
            "colour": [round(c, 3) for c in colour[:3]],
            "bbox": [round(v, 1) for v in (b.XMin, b.YMin, b.ZMin,
                                           b.XMax, b.YMax, b.ZMax)],
            "lines": lines,
        })
    with open(ARGS["out"], "w") as fh:
        json.dump({"source": os.path.basename(ARGS["fcstd"]),
                   "units": "mm, z up, FreeCAD world",
                   "overlays": items}, fh, separators=(",", ":"))
    say("wrote %s: %d overlays in %.0fs" % (ARGS["out"], len(items),
                                            time.time() - started))


main()
