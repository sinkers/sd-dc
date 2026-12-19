"""FreeCAD (freecadcmd) half of the models3d pipeline: resolved feature table -> parametric solid -> STEP + GLB.

Run by build.py:  EQ_JSON=<resolved.json> EQ_OUT=<dir> freecadcmd fc_build.py

Generalised from equipment/poc/fc_build.py (DGX B200 proof of concept):
  * every positioned feature is its own named object/node `feat:<face>:<feature-id>`; zones `zone:<face>:<id>`;
    free solids `part:<id>`; the body `chassis`;
  * repeated features share one mesh (prototype per kind/size/shape signature; instance = node translation);
  * GLB frame per TOOLKIT.md section 6 (lib/glbw.py: device mm under a root that maps to metres, Y up, front -Z).
Faces supported: front, rear, top. Device frame (SCHEMA.md 5.1): X right seen from front, Y to rear, Z up, mm.
"""
import json
import os
import sys

import FreeCAD as App
import Part

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from glbw import GlbBuilder, FRAME_NOTE  # noqa: E402

V = App.Vector
R = json.load(open(os.environ["EQ_JSON"]))
OUT = os.environ["EQ_OUT"]
os.makedirs(OUT, exist_ok=True)
W, D, H = R["W"], R["D"], R["H"]

COL = {
    "chassis": (0.55, 0.57, 0.60, 1), "port": (0.08, 0.08, 0.09, 1), "usb": (0.15, 0.25, 0.55, 1),
    "video": (0.15, 0.25, 0.55, 1), "serial": (0.15, 0.25, 0.55, 1), "power_inlet": (0.05, 0.05, 0.05, 1),
    "psu": (0.30, 0.31, 0.33, 1), "fan": (0.18, 0.19, 0.20, 1), "drive_bay": (0.35, 0.36, 0.38, 1),
    "button": (0.85, 0.85, 0.85, 1), "led": (0.10, 0.75, 0.25, 1), "label": (0.95, 0.95, 0.92, 1),
    "liquid_connector": (0.15, 0.35, 0.85, 1), "handle": (0.20, 0.20, 0.22, 1), "ear": (0.45, 0.46, 0.48, 1),
    "module_bay": (0.40, 0.41, 0.43, 1), "pcie_slot": (0.38, 0.39, 0.41, 1), "ocp_slot": (0.38, 0.39, 0.41, 1),
    "vent": (0.25, 0.26, 0.28, 1), "other": (0.6, 0.3, 0.3, 1), "latch": (0.85, 0.45, 0.10, 1),
    "ground_stud": (0.8, 0.7, 0.2, 1), "display": (0.1, 0.2, 0.3, 1), "cable_exit": (0.3, 0.3, 0.3, 1),
}
PORT_COL = {"osfp": (0.05, 0.05, 0.06, 1), "qsfp": (0.10, 0.10, 0.25, 1), "rj45": (0.12, 0.30, 0.12, 1),
            "sfp": (0.25, 0.10, 0.10, 1), "c13": (0.02, 0.02, 0.02, 1), "c19": (0.02, 0.02, 0.02, 1)}
LED_COL = {"green": (0.1, 0.8, 0.25, 1), "amber": (0.95, 0.6, 0.05, 1), "blue": (0.15, 0.4, 0.95, 1),
           "white": (0.95, 0.95, 0.95, 1), "red": (0.9, 0.1, 0.1, 1), "orange": (0.95, 0.5, 0.05, 1),
           "yellow": (0.95, 0.85, 0.1, 1), "black": (0.05, 0.05, 0.05, 1), "grey": (0.5, 0.5, 0.5, 1)}
POCKET = {"port": 12.0, "usb": 10.0, "video": 8.0, "serial": 8.0, "power_inlet": 14.0, "fan": 6.0,
          "vent": 3.0, "pcie_slot": 2.0, "ocp_slot": 2.0, "drive_bay": 4.0}
PLATES = ("psu", "module_bay")
ZCOL = {"fan_zone": (0.16, 0.17, 0.18, 1), "psu_zone": (0.36, 0.37, 0.39, 1), "io_zone": (0.70, 0.71, 0.73, 1),
        "drive_zone": (0.20, 0.21, 0.22, 1), "zone": (0.30, 0.31, 0.33, 1)}


def colour_of(name, default):
    if not name:
        return default
    if isinstance(name, (list, tuple)):
        return tuple(name) + ((1,) if len(name) == 3 else ())
    return LED_COL.get(str(name).split("/")[0].strip().lower(), default)


def origin(face):
    """Device point of face-frame (0, 0) and the face's in-plane x direction / outward normal."""
    if face == "front":
        return V(0, 0, 0), V(1, 0, 0), V(0, 0, 1), V(0, -1, 0)
    if face == "rear":
        return V(W, D, 0), V(-1, 0, 0), V(0, 0, 1), V(0, 1, 0)
    if face == "top":
        return V(0, 0, H), V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)
    raise ValueError(face)


def at(face, x, y, z_out=0.0):
    o, ex, ey, n = origin(face)
    return o + ex * x + ey * y + n * z_out


def slab(face, cx, cy, w, h, t, z0=0.0):
    """Box centred on (cx, cy) in the face plane, from z0 to z0+t out of the face (t < 0: into the body)."""
    a, b = (z0, z0 + t) if t > 0 else (z0 + t, z0)
    p1 = at(face, cx - w / 2, cy - h / 2, a)
    p2 = at(face, cx + w / 2, cy + h / 2, b)
    lo = V(min(p1.x, p2.x), min(p1.y, p2.y), min(p1.z, p2.z))
    hi = V(max(p1.x, p2.x), max(p1.y, p2.y), max(p1.z, p2.z))
    return Part.makeBox(max(hi.x - lo.x, 0.01), max(hi.y - lo.y, 0.01), max(hi.z - lo.z, 0.01), lo)


def disc(face, cx, cy, r, t, z0=0.0):
    _, _, _, n = origin(face)
    a = z0 if t > 0 else z0 + t
    return Part.makeCylinder(r, abs(t), at(face, cx, cy, a), n)


def feature_shape(face, ft, cx, cy):
    """(shape, colour, cut-or-None) of one feature centred at face point (cx, cy)."""
    k = ft.get("kind", "other")
    w, h = float(ft["w_mm"]), float(ft["h_mm"])
    shape = ft.get("shape", "rect")
    col = COL.get(k, COL["other"])
    cut = None
    zmm = ft.get("z_mm")
    if k in POCKET and not ft.get("_outside"):
        depth = float(ft.get("depth_mm") or POCKET[k])
        if shape == "round":
            cut = disc(face, cx, cy, w / 2, -(depth + 3.0), 3.0)
            s = disc(face, cx, cy, max(w / 2 - 1.0, 0.5), 1.0, -depth)
        else:
            cut = slab(face, cx, cy, w, h, -(depth + 3.0), 3.0)
            s = slab(face, cx, cy, max(w - 1.6, 1), max(h - 1.6, 1), 1.0, -depth)
        if k == "port":
            lab = (ft.get("connector") or "").lower() + " " + (ft.get("label") or "").lower()
            for key, c in PORT_COL.items():
                if key in lab:
                    col = c
                    break
        if k == "fan":
            s = s.fuse(disc(face, cx, cy, min(w, h) * 0.18, 3.0, -depth))
        if k == "drive_bay":
            s = slab(face, cx, cy, max(w - 0.8, 1), max(h - 0.8, 1), 4.5, -depth)   # carrier face ~0.5 proud
            col = COL["drive_bay"]
    elif k == "button":
        s = disc(face, cx, cy, w / 2, 2.0) if shape == "round" else slab(face, cx, cy, w, h, 2.0)
    elif k == "led":
        col = colour_of(ft.get("colour") or "green", LED_COL["green"])
        s = disc(face, cx, cy, max(w, 2) / 2, 1.0) if shape != "rect" else slab(face, cx, cy, w, h, 1.0)
    elif k == "label":
        s = slab(face, cx, cy, w, h, 0.3)
    elif k == "liquid_connector":
        s = disc(face, cx, cy, w / 2, float(zmm if zmm is not None else 40.0))
        lab = (ft.get("label") or "").lower() + " " + ft["id"].lower()
        col = (0.85, 0.15, 0.15, 1) if any(t in lab for t in ("return", "outlet", "-out", "hot")) else col
    elif k == "handle":
        s = slab(face, cx, cy, w, h, float(zmm if zmm is not None else 25.0))
    elif k in PLATES:
        s = slab(face, cx, cy, w, h, 0.8)
    elif k == "ear":
        s = slab(face, cx, cy, w, h, float(zmm if zmm is not None else 3.0))
    elif k == "power_inlet":   # inlet outside the body outline (e.g. on a PSU handle): proud block
        s = slab(face, cx, cy, w, h, float(zmm if zmm is not None else 6.0))
    else:
        s = slab(face, cx, cy, w, h, float(zmm if zmm is not None and zmm > 0 else 0.5))
    if ft.get("colour") and k not in ("led", "liquid_connector"):
        col = colour_of(ft["colour"], col)
    return s, col, cut


def inside(face, ft):
    w, h = float(ft["w_mm"]), float(ft["h_mm"])
    fw, fh = (W, H) if face in ("front", "rear") else (W, D)
    x, y = float(ft["x_mm"]), float(ft["y_mm"])
    return -0.01 <= x - w / 2 and x + w / 2 <= fw + 0.01 and -0.01 <= y - h / 2 and y + h / 2 <= fh + 0.01


chassis = Part.makeBox(W, D, H) if R.get("chassis", "box") == "box" else None
items = []      # dict(name, shape, colour, extras, proto_key, translation)
cuts = []
for fname, fc in (R.get("faces") or {}).items():
    for ft in fc.get("features") or []:
        ft["_outside"] = not inside(fname, ft) or chassis is None
        x, y = float(ft["x_mm"]), float(ft["y_mm"])
        k = ft.get("kind", "other")
        name = f"feat:{fname}:{ft['id']}"
        ex = {"face": fname, "feature": f"{fname}.{ft['id']}", "kind": k, "label": ft.get("label"),
              "port": ft.get("port"), "connector": ft.get("connector"), "x_mm": x, "y_mm": y,
              "w_mm": ft["w_mm"], "h_mm": ft["h_mm"], "tol_mm": ft.get("tol_mm"), "method": ft.get("method"),
              "conf": ft.get("conf"), "callout": ft.get("callout")}
        ex = {a: b for a, b in ex.items() if b is not None}
        # cut at the real place; geometry from a prototype at face (0, 0), translated
        _, _, cut = feature_shape(fname, ft, x, y)
        if cut is not None:
            cuts.append(cut)
        unique = k in PLATES
        if unique:
            s, col, _ = feature_shape(fname, ft, x, y)
            items.append({"name": name, "shape": s, "colour": col, "extras": ex, "key": None, "t": (0, 0, 0)})
        else:
            key = (fname, k, ft.get("shape", "rect"), round(float(ft["w_mm"]), 2), round(float(ft["h_mm"]), 2),
                   ft.get("z_mm"), ft.get("depth_mm"), str(ft.get("colour")), (ft.get("connector") or "").lower(),
                   ft["_outside"], ("return" in (ft.get("label") or "").lower() or "-out" in ft["id"]))
            p0 = at(fname, 0, 0)
            p = at(fname, x, y)
            items.append({"name": name, "shape": None, "ft": ft, "face": fname, "colour": None, "extras": ex, "key": key,
                          "t": (p.x - p0.x, p.y - p0.y, p.z - p0.z)})
    for z in fc.get("zones") or []:
        s = slab(fname, float(z["x_mm"]), float(z["y_mm"]), float(z["w_mm"]), float(z["h_mm"]), 0.2)
        items.insert(0, {"name": f"zone:{fname}:{z['id']}", "shape": s, "colour": ZCOL.get(z.get("kind"), ZCOL["zone"]),
                         "extras": {"face": fname, "kind": z.get("kind"), "label": z.get("label"), "zone": True},
                         "key": None, "t": (0, 0, 0), "zone": True})

for sd in R.get("solids") or []:
    if "box" in sd:
        x0, y0, z0, x1, y1, z1 = sd["box"]
        s = Part.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))
    else:
        c = sd["cyl"]   # [x, y, z, r, len, dx, dy, dz]
        s = Part.makeCylinder(c[3], c[4], V(c[0], c[1], c[2]), V(c[5], c[6], c[7]))
    items.append({"name": f"part:{sd['id']}", "shape": s, "colour": tuple(sd.get("colour", COL["chassis"])),
                  "extras": {k: v for k, v in sd.items() if k not in ("box", "cyl", "colour")}, "key": None, "t": (0, 0, 0)})

if chassis is not None and cuts:
    chassis = chassis.cut(Part.makeCompound(cuts))
# plates and zones must not cover the pockets inside them
for it in items:
    if it["shape"] is not None and (it["extras"].get("zone") or it["extras"].get("kind") in PLATES):
        bb = it["shape"].BoundBox
        hits = [c for c in cuts if bb.intersect(c.BoundBox)]
        if hits:
            it["shape"] = it["shape"].cut(Part.makeCompound(hits))

# prototypes
protos = {}
for it in items:
    if it["key"] is not None and it["key"] not in protos:
        s, col, _ = feature_shape(it["face"], it["ft"], 0.0, 0.0)
        protos[it["key"]] = (s, col)
    if it["key"] is not None:
        it["shape"], it["colour"] = protos[it["key"]]

# ---- STEP: chassis + every feature as a named solid
if os.environ.get("EQ_NO_STEP") != "1":
    doc = App.newDocument("m3d")
    objs = []
    if chassis is not None:
        o = doc.addObject("Part::Feature", "chassis")
        o.Shape = chassis
        objs.append(o)
    for i, it in enumerate(items):
        s = it["shape"].copy()
        if any(it["t"]):
            s.translate(V(*it["t"]))
        o = doc.addObject("Part::Feature", "f%d" % i)
        o.Label = it["name"]
        o.Shape = s
        objs.append(o)
    doc.recompute()
    Part.export(objs, os.path.join(OUT, "model.step"))

# ---- GLB
gb = GlbBuilder()
gb.extras = {"id": R["id"], "frame": FRAME_NOTE, "W_mm": W, "D_mm": D, "H_mm": H}
mesh_cache = {}


def mesh_of(shape, colour, name):
    verts, tris = shape.tessellate(0.25)
    pos, nrm = [], []
    for a, b, c in tris:
        pa, pb, pc = verts[a], verts[b], verts[c]
        n = (pb - pa).cross(pc - pa)
        if n.Length == 0:
            continue
        n.normalize()
        for p in (pa, pb, pc):
            pos += [round(p.x, 3), round(p.y, 3), round(p.z, 3)]
            nrm += [round(n.x, 4), round(n.y, 4), round(n.z, 4)]
    return gb.add_mesh(name, pos, nrm, colour)


nodes = {}
if chassis is not None:
    m = mesh_of(chassis, colour_of(R.get("colour"), COL["chassis"]), "chassis")
    gb.add_node("chassis", m, extras={"id": R["id"], "kind": "chassis", "W_mm": W, "D_mm": D, "H_mm": H})
    nodes["chassis"] = {"kind": "chassis", "bbox_mm": [0, 0, 0, W, D, H]}
for it in items:
    if it["key"] is not None:
        if it["key"] not in mesh_cache:
            mesh_cache[it["key"]] = mesh_of(it["shape"], it["colour"], "proto:" + "/".join(str(k) for k in it["key"][:5]))
        m = mesh_cache[it["key"]]
    else:
        m = mesh_of(it["shape"], it["colour"], it["name"])
    if m is None:
        continue
    gb.add_node(it["name"], m, translation=it["t"], extras=it["extras"])
    bb = it["shape"].BoundBox
    t = it["t"]
    nodes[it["name"]] = dict(it["extras"], bbox_mm=[round(v, 1) for v in (bb.XMin + t[0], bb.YMin + t[1], bb.ZMin + t[2],
                                                                           bb.XMax + t[0], bb.YMax + t[1], bb.ZMax + t[2])])
open(os.path.join(OUT, "model.glb"), "wb").write(gb.build())
json.dump({"nodes": nodes, "triangles": gb.triangles, "meshes": len(gb.meshes)}, open(os.path.join(OUT, "_nodes.json"), "w"))
print(json.dumps({"glb": os.path.join(OUT, "model.glb"), "nodes": len(nodes), "meshes": len(gb.meshes),
                  "triangles": gb.triangles}))
