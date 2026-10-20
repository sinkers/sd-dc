#!/usr/bin/env freecadcmd
"""Export the parts inside linked components one by one, so a sequence can
deliver and install them individually.

    EXPLODE_ARGS='{"fcstd": "site.FCStd", "out": "exploded.glb", "links": ["^POD \\\\d - "]}' \\
        freecadcmd explode_links.py

model-review exports an `App::Link` as one part: right for a review model,
wrong for a sequence that brings 24 racks through a door one at a time. For
every visible link whose label matches one of `links` (regexes), this writes
each solid inside the linked component as its own node, placed where the
link puts it, with a tree path of the link's path, the link's label and the
component's sub-groups (`.../POD 1 - IT RUN/_42_IT_Racks`), so plan
rules can pick out racks, busway or containment.

FreeCAD lists a component's solids twice, once in the `App::Part` and once in
the group that organises them; each is written once, under its group.

Writes <out> and <out minus .glb>.parts.json, the same part table as
model-review's, with `replaces`: the links whose single part these stand in
for. sequence.py drops those single parts when it merges the tables.
"""

import json
import os
import re
import sys
import time

import FreeCAD
import Part

HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = json.loads(os.environ.get("EXPLODE_ARGS", "{}"))
sys.path.insert(0, os.path.abspath(ARGS.get(
    "model_review", os.path.join(HERE, "..", "..", "..", "model-review"))))
from fcstd_gui import (DEFAULT_COLOUR, ancestor_placement,  # noqa: E402
                        apply_container_visibility, facets, parent_map,
                        read_gui_state, say, tree_paths)
from glb import GlbBuilder  # noqa: E402

DATUM = {"App::Plane", "App::Line", "App::Origin", "PartDesign::Plane",
         "PartDesign::Line", "PartDesign::Point"}


def leaves(component):
    """(sub-group labels, subname, object) for each solid, once, deepest group."""
    out, seen = [], set()

    def walk(group, path, sub):
        kids = list(getattr(group, "Group", []) or [])
        # groups first, so a solid is claimed by the group that organises it
        for c in sorted(kids, key=lambda c: 0 if getattr(c, "Group", None) else 1):
            if getattr(c, "Group", None) is not None and c.TypeId not in DATUM \
                    and "Group" in c.PropertiesList:
                walk(c, path + [c.Label], sub + c.Name + ".")
            elif c.Name not in seen:
                seen.add(c.Name)
                out.append((path, sub + c.Name + ".", c))

    walk(component, [], "")
    return out


def main():
    if not ARGS.get("fcstd") or not ARGS.get("out") or not ARGS.get("links"):
        raise SystemExit(__doc__)
    started = time.time()
    state = read_gui_state(ARGS["fcstd"])
    doc = FreeCAD.openDocument(ARGS["fcstd"])
    apply_container_visibility(doc, dict(state))
    paths, parents = tree_paths(doc), parent_map(doc)
    pats = [re.compile(p) for p in ARGS["links"]]
    deflection = float(ARGS.get("deflection", 12.0))
    angular = float(ARGS.get("angular", 30.0))

    builder, table, replaced = GlbBuilder(), [], []
    for link in doc.Objects:
        if link.TypeId != "App::Link" or not any(p.search(link.Label) for p in pats):
            continue
        if not state.get(link.Name, (True, None))[0]:
            continue
        target = link.getLinkedObject()
        replaced.append(link.Name)
        ancestors = ancestor_placement(link, parents)
        n = 0
        for groups, sub, obj in leaves(target):
            if obj.TypeId in DATUM:
                continue
            visible, colour = state.get(obj.Name, (True, DEFAULT_COLOUR))
            if not visible:
                continue
            try:
                shape = Part.getShape(link, sub, needSubElement=False, transform=True)
            except Exception:
                continue
            if shape.isNull() or not shape.Faces:
                continue
            shape = shape.copy()
            shape.Placement = ancestors.multiply(shape.Placement)
            positions, normals = facets(shape, deflection, angular)
            if not positions:
                continue
            name = f"{link.Name}:{obj.Name}"
            path = paths.get(link.Name, []) + [link.Label] + groups
            mesh = builder.add_mesh(obj.Label, positions, normals, colour)
            builder.add_instance(obj.Label, mesh, path=path,
                                 extras={"name": name, "label": obj.Label})
            b = shape.BoundBox
            table.append({"name": name, "label": obj.Label, "path": path, "mesh": mesh,
                          "bbox": [round(v, 1) for v in (b.XMin, b.YMin, b.ZMin,
                                                         b.XMax, b.YMax, b.ZMax)]})
            n += 1
        say(f"{link.Label}: {n} parts")

    if not table:
        raise SystemExit("no visible link matched; nothing written")
    with open(ARGS["out"], "wb") as fh:
        fh.write(builder.build())
    with open(os.path.splitext(ARGS["out"])[0] + ".parts.json", "w") as fh:
        json.dump({"source": os.path.basename(ARGS["fcstd"]), "replaces": replaced,
                   "units": "source mm, glb metres", "part_table": table}, fh, indent=1)
    say(f"wrote {ARGS['out']}: {len(table)} parts from {len(replaced)} links, "
        f"{os.path.getsize(ARGS['out']) / 1e6:.1f} MB, {time.time() - started:.0f}s")


main()
