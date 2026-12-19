"""FreeCAD (freecadcmd) half of the PoC: build an LOD 300 parametric solid model from a
model file's faces and export STEP plus a GLB with one named node per feature.

Run through poc/build_model.py, which converts YAML to JSON and sets the environment:
  EQ_JSON=<model.json> EQ_OUT=<dir> SDDC_MODEL_REVIEW=<sd-dc/model-review> freecadcmd poc/fc_build.py

Frames (SCHEMA.md section 5.1): device origin = front-bottom-left of the chassis body, X right (seen from the
front), Y to the rear, Z up. Face coordinates (x right as seen facing that face, y up) are mapped:
front (x, y) -> (x, 0, y); rear (x, y) -> (W - x, D, y).
"""
import json
import os
import sys

import FreeCAD as App
import Part

sys.path.insert(0, os.environ.get("SDDC_MODEL_REVIEW") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "model-review"))
from glb import GlbBuilder  # noqa: E402

V = App.Vector
doc_in = json.load(open(os.environ["EQ_JSON"]))
out = os.environ["EQ_OUT"]
os.makedirs(out, exist_ok=True)


def val(x):
    return x["v"] if isinstance(x, dict) and "v" in x else x


body = doc_in["physical"]["body"]
W, D, H = (float(val(body[k])) for k in ("w_mm", "d_mm", "h_mm"))

COL = {
    "chassis": (0.55, 0.57, 0.60, 1), "port": (0.08, 0.08, 0.09, 1), "usb": (0.15, 0.25, 0.55, 1),
    "video": (0.15, 0.25, 0.55, 1), "serial": (0.15, 0.25, 0.55, 1), "power_inlet": (0.05, 0.05, 0.05, 1),
    "psu": (0.30, 0.31, 0.33, 1), "fan": (0.18, 0.19, 0.20, 1), "drive_bay": (0.35, 0.36, 0.38, 1),
    "button": (0.85, 0.85, 0.85, 1), "led": (0.10, 0.75, 0.25, 1), "label": (0.95, 0.95, 0.92, 1),
    "liquid_connector": (0.15, 0.35, 0.85, 1), "handle": (0.20, 0.20, 0.22, 1), "ear": (0.45, 0.46, 0.48, 1),
    "module_bay": (0.40, 0.41, 0.43, 1), "pcie_slot": (0.38, 0.39, 0.41, 1), "ocp_slot": (0.38, 0.39, 0.41, 1),
    "vent": (0.25, 0.26, 0.28, 1), "other": (0.6, 0.3, 0.3, 1), "latch": (0.85, 0.45, 0.10, 1),
    "ground_stud": (0.8, 0.7, 0.2, 1), "display": (0.1, 0.2, 0.3, 1),
}
# Port cages: socket colour by connector family, so OSFP/QSFP/RJ45 read differently in the viewer
PORT_COL = {"osfp": (0.05, 0.05, 0.06, 1), "qsfp": (0.10, 0.10, 0.25, 1), "rj45": (0.12, 0.30, 0.12, 1),
            "sfp": (0.25, 0.10, 0.10, 1)}
LED_COL = {"green": (0.1, 0.8, 0.25, 1), "amber": (0.95, 0.6, 0.05, 1), "blue": (0.15, 0.4, 0.95, 1),
           "white": (0.95, 0.95, 0.95, 1), "red": (0.9, 0.1, 0.1, 1)}
POCKET = {"port": 12.0, "usb": 10.0, "video": 8.0, "serial": 8.0, "power_inlet": 14.0, "fan": 6.0,
          "vent": 3.0, "pcie_slot": 2.0, "ocp_slot": 2.0}


def place(face, x, y, z_out=0.0):
    """Face point -> device point; z_out = distance out of the face (proud = +)."""
    if face == "front":
        return V(x, -z_out, y)
    if face == "rear":
        return V(W - x, D + z_out, y)
    raise ValueError(face)


def slab(face, cx, cy, w, h, t, z0=0.0):
    """Rectangular solid centred on (cx, cy) in the face plane, from z0 to z0+t out of the face."""
    lo = place(face, cx - w / 2, cy - h / 2, z0)
    if face == "front":
        return Part.makeBox(w, t, h, V(lo.x, lo.y - t, lo.z)) if t > 0 else Part.makeBox(w, -t, h, V(lo.x, lo.y, lo.z))
    # rear: x mirrored
    x0 = W - (cx + w / 2)
    if t > 0:
        return Part.makeBox(w, t, h, V(x0, D + z0, cy - h / 2))
    return Part.makeBox(w, -t, h, V(x0, D + z0 + t, cy - h / 2))


def disc(face, cx, cy, r, t, z0=0.0):
    p = place(face, cx, cy, z0)
    if face == "front":
        return Part.makeCylinder(r, abs(t), p if t > 0 else V(p.x, p.y, p.z), V(0, -1 if t > 0 else 1, 0))
    return Part.makeCylinder(r, abs(t), p, V(0, 1 if t > 0 else -1, 0))


chassis = Part.makeBox(W, D, H)
parts = []  # (name, shape, colour, extras)
cuts = []

for face_name in ("front", "rear"):
    face = (doc_in.get("faces") or {}).get(face_name) or {}
    for ft in face.get("features") or []:
        k = ft.get("kind", "other")
        x, y = float(val(ft["x_mm"])), float(val(ft["y_mm"]))
        w = float(val(ft.get("w_mm") or 6))
        h = float(val(ft.get("h_mm") or 6))
        shape = ft.get("shape", "rect")
        name = f"{face_name}.{ft['id']}"
        extras = {"face": face_name, "kind": k, "label": ft.get("label"), "port": ft.get("port"),
                  "x_mm": x, "y_mm": y, "w_mm": w, "h_mm": h, "tol_mm": ft.get("tol_mm", face.get("tol_mm")),
                  "method": face.get("method"), "callout": ft.get("callout")}
        col = COL.get(k, COL["other"])
        inside_body = 0 <= x - w / 2 and x + w / 2 <= W + 0.01 and 0 <= y - h / 2 and y + h / 2 <= H + 0.01
        if k in POCKET and inside_body:
            depth = POCKET[k]
            if shape == "round":
                cuts.append(disc(face_name, x, y, w / 2, -(depth + 3.0), 3.0))
                s = disc(face_name, x, y, w / 2 - 1.0, 1.0, -depth)
            else:
                cuts.append(slab(face_name, x, y, w, h, -(depth + 3.0), 3.0))
                s = slab(face_name, x, y, max(w - 1.6, 1), max(h - 1.6, 1), 1.0, -depth)
            if k == "port":
                lab = (ft.get("label") or "").lower() + " " + (ft.get("connector") or "").lower()
                for key, c in PORT_COL.items():
                    if key in lab:
                        col = c
                        break
            if k == "fan":
                # fan: recessed disc plus a hub
                s = s.fuse(disc(face_name, x, y, w * 0.18, 3.0, -depth))
        elif k == "button":
            s = disc(face_name, x, y, w / 2, 2.0) if shape == "round" else slab(face_name, x, y, w, h, 2.0)
        elif k == "led":
            col = LED_COL.get((ft.get("colour") or "green").split("/")[0].strip().lower(), LED_COL["green"])
            s = disc(face_name, x, y, max(w, 2) / 2, 1.0) if shape != "rect" else slab(face_name, x, y, w, h, 1.0)
        elif k == "label":
            s = slab(face_name, x, y, w, h, 0.3)
        elif k == "liquid_connector":
            col = (0.85, 0.15, 0.15, 1) if "return" in (ft.get("label") or "").lower() or "out" in ft["id"] else col
            s = disc(face_name, x, y, w / 2, float(ft.get("z_mm") or 40.0))
        elif k == "handle":
            s = slab(face_name, x, y, w, h, float(ft.get("z_mm") or 25.0))
        elif k in ("psu", "drive_bay", "module_bay"):
            s = slab(face_name, x, y, w, h, 0.8)
        elif k == "ear":
            s = slab(face_name, x, y, w, h, 3.0)
        else:
            s = slab(face_name, x, y, w, h, 0.5)
        parts.append((name, s, col, extras))

ZCOL = {"fan_zone": (0.16, 0.17, 0.18, 1), "psu_zone": (0.36, 0.37, 0.39, 1), "io_zone": (0.70, 0.71, 0.73, 1),
        "drive_zone": (0.20, 0.21, 0.22, 1), "zone": (0.30, 0.31, 0.33, 1)}
for face_name in ("front", "rear"):
    face = (doc_in.get("faces") or {}).get(face_name) or {}
    for z in face.get("zones") or []:
        s = slab(face_name, float(z["x_mm"]), float(z["y_mm"]), float(z["w_mm"]), float(z["h_mm"]), 0.2)
        parts.insert(0, (f"{face_name}.{z['id']}", s, ZCOL.get(z.get("kind"), ZCOL["zone"]),
                         {"face": face_name, "kind": z.get("kind"), "label": z.get("label"), "zone": True}))

for c in cuts:
    chassis = chassis.cut(c)
# zone plates and module faces must not cover the pockets of ports/inlets inside them
for i, (name, shp, col, ex) in enumerate(parts):
    if ex.get("zone") or ex.get("kind") in ("psu", "module_bay", "drive_bay"):
        bb = shp.BoundBox
        for c in cuts:
            if bb.intersect(c.BoundBox):
                shp = shp.cut(c)
        parts[i] = (name, shp, col, ex)

# STEP: chassis plus every feature, as one compound with named solids in an App document
doc = App.newDocument("poc")
o = doc.addObject("Part::Feature", "chassis")
o.Shape = chassis
objs = [o]
for name, s, col, ex in parts:
    f = doc.addObject("Part::Feature", name.replace(".", "_").replace("-", "_"))
    f.Label = name
    f.Shape = s
    objs.append(f)
doc.recompute()
step_path = os.path.join(out, doc_in["id"] + ".step")
Part.export(objs, step_path)

# GLB: one node per feature, extras carry label / port / tolerance for the viewer
gb = GlbBuilder()
meshes_json = []


def add(name, shape, colour, extras):
    verts, tris = shape.tessellate(0.2)
    pos, nrm = [], []
    for a, b, c in tris:
        pa, pb, pc = verts[a], verts[b], verts[c]
        n = (pb - pa).cross(pc - pa)
        if n.Length == 0:
            continue
        n.normalize()
        for p in (pa, pb, pc):
            pos += [p.x, p.y, p.z]
            nrm += [n.x, n.y, n.z]
    m = gb.add_mesh(name, pos, nrm, colour)
    if m is not None:
        gb.add_instance(name, m, extras=extras)
        meshes_json.append({"name": name, "colour": colour, "extras": extras})


add("chassis", chassis, COL["chassis"], {"id": doc_in["id"], "model": doc_in["model"], "vendor": doc_in["vendor"],
                                          "W": W, "D": D, "H": H, "frame": "device: origin front-bottom-left, X right, Y rear, Z up, mm"})
for name, s, col, ex in parts:
    add(name, s, col, ex)
glb_path = os.path.join(out, doc_in["id"] + ".glb")
open(glb_path, "wb").write(gb.build())
json.dump({"W": W, "D": D, "H": H, "nodes": meshes_json}, open(os.path.join(out, "nodes.json"), "w"), indent=1)
print(json.dumps({"step": step_path, "glb": glb_path, "features": len(parts), "triangles": gb.unique_triangles}))
