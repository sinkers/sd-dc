#!/usr/bin/env python3
"""Export a rack layout (layout.json) as a GLB of LOD-1 boxes for the sd-dc model-review viewer.

    SDDC=/path/to/sd-dc python3 tools/export_glb.py out/<name>/layout.json out/<name>/racks.glb

LOD 1: every racked item is a box of its catalogue envelope (19" width, RU height, depth),
coloured by category, one shared mesh per equipment type (instancing), named by device id
with rack / role / equipment / kW in node extras so the viewer's click-to-identify works.
Racks are drawn as open frames. Rack positions are INDICATIVE (two facing rows per pod),
until the stage-4 hall layout supplies real positions.

Reuses sd-dc model-review/glb.py (dependency-free GLB writer).
"""
import json
import os
import pathlib
import sys

U = 44.45
RACK_W, RACK_D = 600.0, 1200.0
EQ_W = 482.6
COLOURS = [
    ("it.gpu", (0.18, 0.49, 0.31, 1)), ("infiniband", (0.48, 0.25, 0.69, 1)), (".oob", (0.54, 0.54, 0.16, 1)),
    ("it.network", (0.12, 0.44, 0.70, 1)), ("it.storage", (0.69, 0.42, 0.12, 1)), ("it.server", (0.29, 0.42, 0.54, 1)),
    ("power", (0.64, 0.2, 0.2, 1)), ("cooling", (0.16, 0.54, 0.6, 1)), ("blank", (0.25, 0.25, 0.25, 1)),
]


def colour(cat):
    for k, c in COLOURS:
        if k in cat:
            return c
    return (0.6, 0.6, 0.58, 1)


def box(w, d, h):
    """Faceted box, origin at its min corner, mm, Z up: (positions, normals) non-indexed."""
    x0, y0, z0, x1, y1, z1 = 0, 0, 0, w, d, h
    faces = [((0, 0, -1), [(x0, y0, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0)]),
             ((0, 0, 1), [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y0, z1), (x1, y1, z1), (x0, y1, z1)]),
             ((0, -1, 0), [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z0), (x1, y0, z1), (x0, y0, z1)]),
             ((0, 1, 0), [(x0, y1, z0), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)]),
             ((-1, 0, 0), [(x0, y0, z0), (x0, y1, z1), (x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)]),
             ((1, 0, 0), [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z0), (x1, y1, z1), (x1, y0, z1)])]
    pos, nrm = [], []
    for n, vs in faces:
        for v in vs:
            pos += v
            nrm += n
    return pos, nrm


def frame(h):
    """Open rack frame: 4 corner posts, top and bottom plates, as one mesh."""
    pos, nrm = [], []
    parts = [((0, 0, 0), (40, 40, h)), ((RACK_W - 40, 0, 0), (40, 40, h)), ((0, RACK_D - 40, 0), (40, 40, h)),
             ((RACK_W - 40, RACK_D - 40, 0), (40, 40, h)), ((0, 0, 0), (RACK_W, RACK_D, 20)), ((0, 0, h - 20), (RACK_W, RACK_D, 20))]
    for (ox, oy, oz), (w, d, hh) in parts:
        p, n = box(w, d, hh)
        for i in range(0, len(p), 3):
            pos += [p[i] + ox, p[i + 1] + oy, p[i + 2] + oz]
        nrm += n
    return pos, nrm


def main(layout_path, out_path):
    sys.path.insert(0, str(pathlib.Path(os.environ.get("SDDC", "")) / "model-review"))
    from glb import GlbBuilder
    L = json.loads(pathlib.Path(layout_path).read_text())
    E = L["equipment"]
    g = GlbBuilder()
    meshes = {}
    pods = {}
    for r in L["racks"]:
        pods.setdefault(r.get("pod") or "cluster", []).append(r)
    plinth = 100.0
    y_pod = 0.0
    for pod, racks in pods.items():
        half = (len(racks) + 1) // 2
        for i, r in enumerate(racks):
            row, col = divmod(i, half)
            # row 0 faces -Y, row 1 faces +Y across a 1200 mm hot aisle
            x = col * RACK_W
            y = y_pod + row * (RACK_D + 1200.0)
            h = r["rack_u"] * U + 2 * plinth
            key = ("frame", r["rack_u"])
            if key not in meshes:
                meshes[key] = g.add_mesh("rack_frame", *frame(h), (0.35, 0.35, 0.37, 1))
            g.add_instance(r["id"], meshes[key], (x, y, 0), path=[pod, r["id"]],
                           extras={"label": f"{r['id']} ({r['template']})", "kw_nameplate": r["totals"]["nameplate_kw"]})
            front_y = y if row == 0 else y + RACK_D
            for s in r["slots"]:
                e = E.get(s["equipment"], {"category": "it.passive", "model": s["equipment"]})
                d = float(e.get("depth_mm") or (min(RACK_D - 100, 900) if not e["category"].startswith("it.passive") else 60))
                hh = s["ru"] * U - 1.0
                mk = (s["equipment"], d, row)
                if mk not in meshes:
                    meshes[mk] = g.add_mesh(s["equipment"], *box(EQ_W, d, hh), colour(e["category"]))
                ey = front_y if row == 0 else front_y - d
                ez = plinth + (s["u"] - 1) * U
                name = s.get("device") or f"{r['id']}-U{s['u'] + s['ru'] - 1:02d}-{s['role']}"
                g.add_instance(name, meshes[mk], (x + (RACK_W - EQ_W) / 2, ey, ez), path=[pod, r["id"], s["role"], name],
                               extras={"label": f"{name}: {e.get('vendor', '')} {e.get('model', '')}", "equipment": s["equipment"],
                                       "role": s["role"], "kw_nameplate": (e.get("power") or {}).get("nameplate_kw")})
        y_pod += 2 * RACK_D + 1200.0 + 3000.0
    pathlib.Path(out_path).write_bytes(g.build())
    print(f"{g.instance_count} instances, {g.mesh_count} meshes -> {out_path}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
