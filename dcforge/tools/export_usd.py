#!/usr/bin/env python3
"""Export a rack layout (layout.json) as OpenUSD: the hall, aisles, CDUs, racks and every racked item.

    python3 tools/export_usd.py out/<name>/layout.json out/<name>/hall.usda            # text layer
    python3 tools/export_usd.py out/<name>/layout.json out/<name>/hall.usdz            # package (AR Quick Look, Omniverse)
    python3 tools/export_usd.py out/<name>/layout.json hall.usda --flat                # no instancing (simple viewers)
    python3 tools/export_usd.py out/<name>/layout.json web.usdz --flat --text          # flat text package (three.js)

No dependency: the .usda is written as text. With usd-core installed (`pip install usd-core`) a .usdz carries a
binary .usdc layer; without it the package carries the .usda (valid USD, but not every AR viewer reads it).

Stage: Z up, millimetres (metersPerUnit 0.001), plan x east, plan y south mapped to -Y so north is +Y.
Positions are the layout's hall positions (hall.rows, racks[].position), not indicative ones.

    /Hall                        Xform, kind assembly, dcforge:* totals
      /Floor, /Aisles/<id>       floor slab; cold aisles tinted blue, hot aisles red, containment as glass
      /CDUs/<id>                 in-row CDUs with their sizing basis
      /Racks/<rack>              Xform, kind component, rack totals (kW, liquid, air)
        /Frame/Post<n>           open frame (posts and plates)
        /<device>                Xform per slot: equipment, role, U, kW and the basis of the nameplate figure,
                                 with its box as /Geom (--flat) or referenced from /Prototypes (instanceable)
    /Prototypes/Box_<look>_<w>x<d>x<h>   one box per size and colour, shared by every item of that size
    /Looks/<category>            UsdPreviewSurface per category colour

Item geometry is LOD 1: a box of the catalogue envelope (19" width, RU height, depth). Item attributes are under the
`dcforge:` namespace so a USD tool can select, for example, every GPU node or every estimate.
"""
import json
import pathlib
import re
import struct
import sys
import zipfile
import zlib

U = 44.45
EQ_W = 482.6
PLINTH = 100.0
COLOURS = [  # same palette as export_glb.py
    ("gpu", "it.gpu", (0.18, 0.49, 0.31)), ("infiniband", "infiniband", (0.48, 0.25, 0.69)), ("oob", ".oob", (0.54, 0.54, 0.16)),
    ("network", "it.network", (0.12, 0.44, 0.70)), ("storage", "it.storage", (0.69, 0.42, 0.12)),
    ("server", "it.server", (0.29, 0.42, 0.54)), ("power", "power", (0.64, 0.2, 0.2)), ("cooling", "cooling", (0.16, 0.54, 0.6)),
    ("blank", "blank", (0.25, 0.25, 0.25)),
]
LOOKS = {k: c for k, _, c in COLOURS} | {"other": (0.6, 0.6, 0.58), "frame": (0.2, 0.2, 0.22), "floor": (0.78, 0.78, 0.76),
                                         "cold": (0.55, 0.7, 0.9), "hot": (0.92, 0.55, 0.5), "glass": (0.85, 0.9, 0.95),
                                         "cdu": (0.16, 0.54, 0.6)}


def look_for(cat):
    for k, sub, _ in COLOURS:
        if sub in (cat or ""):
            return k
    return "other"


def ident(s):
    s = re.sub(r"[^A-Za-z0-9_]", "_", str(s))
    return s if s and not s[0].isdigit() else "_" + s


def q(s):
    return json.dumps(str(s))  # USD string literal: double quotes, JSON escapes are compatible


def num(v):
    return "None" if v is None else f"{float(v):.6g}"


def box_mesh(w, d, h, indent):
    """Mesh of a box from (0,0,0) to (w,d,h): 24 points so each face has its own normals."""
    x, y, z = w, d, h
    faces = [((0, 0, -1), [(0, 0, 0), (0, y, 0), (x, y, 0), (x, 0, 0)]), ((0, 0, 1), [(0, 0, z), (x, 0, z), (x, y, z), (0, y, z)]),
             ((0, -1, 0), [(0, 0, 0), (x, 0, 0), (x, 0, z), (0, 0, z)]), ((0, 1, 0), [(0, y, 0), (0, y, z), (x, y, z), (x, y, 0)]),
             ((-1, 0, 0), [(0, 0, 0), (0, 0, z), (0, y, z), (0, y, 0)]), ((1, 0, 0), [(x, 0, 0), (x, y, 0), (x, y, z), (x, 0, z)])]
    pts = [p for _, vs in faces for p in vs]
    nrm = [n for n, vs in faces for _ in vs]
    f = lambda t: "(" + ", ".join(f"{v:g}" for v in t) + ")"
    i = " " * indent
    return (f"{i}int[] faceVertexCounts = [{', '.join(['4'] * 6)}]\n"
            f"{i}int[] faceVertexIndices = [{', '.join(str(k) for k in range(24))}]\n"
            f"{i}point3f[] points = [{', '.join(f(p) for p in pts)}]\n"
            f"{i}normal3f[] normals = [{', '.join(f(n) for n in nrm)}] (\n{i}    interpolation = \"vertex\"\n{i})\n"
            f"{i}uniform token subdivisionScheme = \"none\"\n"
            f"{i}float3[] extent = [(0, 0, 0), ({x:g}, {y:g}, {z:g})]\n")


class Writer:
    def __init__(self, flat):
        self.flat = flat
        self.protos = {}  # (w, d, h, look) -> prim name
        self.out = []

    def mesh(self, name, w, d, h, look, at, indent, attrs=""):
        """An item: an Xform at `at` (min corner) holding a box Mesh "Geom", or referencing a prototype box.

        Transforms are matrix4d xformOp:transform and the material is bound on the Xform, so the simple USDA
        readers (three.js USDZLoader) read the flat form too."""
        i = " " * indent
        key = (round(w, 1), round(d, 1), round(h, 1), look)
        tr = (f"{i}    matrix4d xformOp:transform = ( (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), ({at[0]:g}, {at[1]:g}, {at[2]:g}, 1) )\n"
              f"{i}    uniform token[] xformOpOrder = [\"xformOp:transform\"]\n")
        if self.flat:
            return (f"{i}def Xform \"{name}\" (\n{i}    prepend apiSchemas = [\"MaterialBindingAPI\"]\n{i})\n{i}{{\n" + tr
                    + f"{i}    rel material:binding = </Looks/{look}>\n" + attrs
                    + f"{i}    def Mesh \"Geom\"\n{i}    {{\n" + box_mesh(*key[:3], indent + 8) + f"{i}    }}\n{i}}}\n")
        if key not in self.protos:
            self.protos[key] = f"Box_{look}_{int(key[0])}x{int(key[1])}x{int(key[2])}"
        return (f"{i}def Xform \"{name}\" (\n{i}    instanceable = true\n{i}    prepend references = </Prototypes/{self.protos[key]}>\n{i})\n"
                f"{i}{{\n" + tr + attrs + f"{i}}}\n")

    def prototypes(self):
        if self.flat:
            return ""
        s = "class Scope \"Prototypes\"\n{\n"
        for (w, d, h, look), name in self.protos.items():
            s += (f"    def Xform \"{name}\"\n    {{\n        def Mesh \"Geom\" (\n            prepend apiSchemas = [\"MaterialBindingAPI\"]\n        )\n        {{\n"
                  + box_mesh(w, d, h, 12) + f"            rel material:binding = </Looks/{look}>\n        }}\n    }}\n")
        return s + "}\n\n"


def looks():
    s = "def Scope \"Looks\"\n{\n"
    for k, (r, g, b) in LOOKS.items():
        op = 0.25 if k == "glass" else 1.0
        rough = 0.15 if k == "glass" else 0.6
        s += (f"    def Material \"{k}\"\n    {{\n        token outputs:surface.connect = </Looks/{k}/Surface.outputs:surface>\n"
              f"        def Shader \"Surface\"\n        {{\n            uniform token info:id = \"UsdPreviewSurface\"\n"
              f"            color3f inputs:diffuseColor = ({r}, {g}, {b})\n            float inputs:roughness = {rough}\n"
              f"            float inputs:metallic = 0\n            float inputs:opacity = {op}\n"
              f"            token outputs:surface\n        }}\n    }}\n")
    return s + "}\n\n"


def frame_parts(rack_u, w, d):
    h = rack_u * U + 2 * PLINTH
    return [((0, 0, 0), (40, 40, h)), ((w - 40, 0, 0), (40, 40, h)), ((0, d - 40, 0), (40, 40, h)), ((w - 40, d - 40, 0), (40, 40, h)),
            ((0, 0, 0), (w, d, 20)), ((0, 0, h - 20), (w, d, 20))]


def attr_block(kv, indent):
    i = " " * indent
    s = ""
    for k, (typ, v) in kv.items():
        if v is None:
            continue
        s += f"{i}custom {typ} dcforge:{k} = {q(v) if typ == 'string' else num(v) if typ == 'double' else v}\n"
    return s


def build(L, flat=False):
    E = L.get("equipment") or {}
    H = L.get("hall") or {}
    t = L.get("totals") or {}
    a = L.get("architecture") or {}
    W = Writer(flat)
    ext = H.get("extent_mm") or {}
    body = []
    # floor and aisles (plan y south -> stage -Y)
    fw, fd = float(ext.get("w") or 0), float(ext.get("d") or 0)
    if fw and fd:
        body.append(W.mesh("Floor", fw, fd, 10, "floor", (0, -fd, -10), 4))
    al = []
    for x in H.get("aisles") or []:
        w, d = x["x1"] - x["x0"], x["y1"] - x["y0"]
        al.append(W.mesh(ident(x["id"]), w, d, 2, "hot" if x["kind"] == "hot" else "cold", (x["x0"], -x["y1"], 0), 8,
                         attr_block({"aisle": ("string", x["kind"]), "contained": ("bool", str(bool(x.get("contained"))).lower())}, 12)))
        if x.get("contained"):  # containment: roof and end doors as glass, at rack height
            top = 48 * U + 2 * PLINTH
            al.append(W.mesh(ident(x["id"]) + "_roof", w, d, 10, "glass", (x["x0"], -x["y1"], top), 8))
            al.append(W.mesh(ident(x["id"]) + "_door_w", 20, d, top, "glass", (x["x0"] - 20, -x["y1"], 0), 8))
            al.append(W.mesh(ident(x["id"]) + "_door_e", 20, d, top, "glass", (x["x1"], -x["y1"], 0), 8))
    if al:
        body.append("    def Scope \"Aisles\"\n    {\n" + "".join(al) + "    }\n")
    cd = []
    for c in H.get("cdus") or []:
        cd.append(W.mesh(ident(c["id"]), c["w_mm"], c["d_mm"], 2000, "cdu", (c["x_mm"], -(c["y_mm"] + c["d_mm"]), 0), 8,
                         attr_block({"equipment": ("string", c.get("equipment")), "row": ("string", c.get("row")),
                                     "basis": ("string", c.get("basis"))}, 12)))
    if cd:
        body.append("    def Scope \"CDUs\"\n    {\n" + "".join(cd) + "    }\n")
    # racks
    rk = []
    n_items = 0
    for r in L["racks"]:
        p = r.get("position") or {}
        rw, rd = float(p.get("w_mm") or H.get("rack_w_mm") or 600), float(p.get("d_mm") or H.get("rack_d_mm") or 1200)
        x0, y0 = float(p.get("x_mm") or 0), float(p.get("y_mm") or 0)
        front_n = (p.get("front") or "N") == "N"
        tt = r.get("totals") or {}
        s = (f"        def Xform \"{ident(r['id'])}\" (\n            kind = \"component\"\n        )\n        {{\n"
             f"            matrix4d xformOp:transform = ( (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), ({x0:g}, {-(y0 + rd):g}, 0, 1) )\n"
             f"            uniform token[] xformOpOrder = [\"xformOp:transform\"]\n"
             + attr_block({"rack": ("string", r["id"]), "type": ("string", r.get("template")), "title": ("string", r.get("title")),
                           "row": ("string", p.get("row")), "front": ("string", p.get("front")),
                           "nameplate_kw": ("double", tt.get("nameplate_kw")), "design_kw": ("double", tt.get("design_kw")),
                           "to_liquid_kw": ("double", tt.get("to_liquid_kw")), "to_air_kw": ("double", tt.get("to_air_kw")),
                           "power_limit_kw": ("double", r.get("power_limit_kw"))}, 12))
        fr = "".join(W.mesh(f"Post{k}", *dims, "frame", o, 16) for k, (o, dims) in enumerate(frame_parts(r["rack_u"], rw, rd)))
        s += "            def Xform \"Frame\"\n            {\n" + fr + "            }\n"
        for sl in r.get("slots") or []:
            e = E.get(sl["equipment"]) or {"category": "it.passive", "model": sl["equipment"]}
            cat = e.get("category") or ""
            d = float(e.get("depth_mm") or (min(rd - 100, 900) if not cat.startswith("it.passive") else 60))
            d = min(d, rd - 40)
            h = sl["ru"] * U - 1.0
            ly = 0 if front_n else rd - d  # rack-local plan y of the item's near edge (0 = north face)
            at = ((rw - EQ_W) / 2, rd - ly - d, PLINTH + (sl["u"] - 1) * U)  # stage coords inside the rack Xform
            dev = sl.get("device") or f"{r['id']}-U{sl['u'] + sl['ru'] - 1:02d}-{sl['role']}"
            dp = next((x for x in [L.get("_dev", {}).get(dev)] if x), None) or {}
            pw = dp.get("power") or {}
            s += W.mesh(ident(dev), EQ_W, d, h, look_for(cat), at, 12, attr_block({
                "device": ("string", dev), "equipment": ("string", sl["equipment"]), "role": ("string", sl.get("role")),
                "vendor": ("string", e.get("vendor")), "model": ("string", e.get("model")), "category": ("string", cat),
                "u": ("int", sl["u"]), "ru": ("int", sl["ru"]),
                "nameplate_kw": ("double", pw.get("nameplate_kw")), "design_kw": ("double", pw.get("design_kw")),
                "to_liquid_kw": ("double", pw.get("to_liquid_kw")),
                "nameplate_basis": ("string", (pw.get("basis") or {}).get("nameplate_kw"))}, 16))
            n_items += 1
        rk.append(s + "        }\n")
    body.append("    def Scope \"Racks\"\n    {\n" + "".join(rk) + "    }\n")
    head = ("#usda 1.0\n(\n    defaultPrim = \"Hall\"\n    metersPerUnit = 0.001\n    upAxis = \"Z\"\n"
            f"    doc = {q('dcforge layout ' + str((L.get('request') or {}).get('arch')) + ': ' + str(a.get('title') or ''))}\n)\n\n")
    hall = ("def Xform \"Hall\" (\n    kind = \"assembly\"\n)\n{\n"
            + attr_block({"architecture": ("string", a.get("title") or a.get("id")), "schema": ("string", L.get("schema")),
                          "racks": ("int", t.get("racks")), "gpus": ("int", t.get("gpus")),
                          "nameplate_kw": ("double", t.get("nameplate_kw")), "design_kw": ("double", t.get("design_kw")),
                          "to_liquid_kw": ("double", t.get("to_liquid_kw")), "to_air_kw": ("double", t.get("to_air_kw")),
                          "containment": ("string", H.get("containment"))}, 4)
            + "".join(body) + "}\n\n")
    return head + looks() + W.prototypes() + hall, {"racks": len(L["racks"]), "items": n_items,
                                                     "prototypes": len(W.protos), "flat": flat}


def usdz(files, out):
    """Write a .usdz: an uncompressed zip whose file data starts on 64-byte boundaries (the USDZ rule)."""
    with open(out, "wb") as fh:
        cd = []
        for name, data in files:
            nb = name.encode()
            off = fh.tell()
            pad = (-(off + 30 + len(nb) + 4)) % 64  # 4 = extra-field header
            extra = struct.pack("<HH", 0x1986, pad) + b"\0" * pad  # 0x1986: the padding id OpenUSD itself writes
            crc = zlib.crc32(data) & 0xFFFFFFFF
            fh.write(struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 33, crc, len(data), len(data), len(nb), len(extra)))
            fh.write(nb + extra)
            assert fh.tell() % 64 == 0
            fh.write(data)
            cd.append((nb, crc, len(data), off))
        start = fh.tell()
        for nb, crc, n, off in cd:
            fh.write(struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 33, crc, n, n, len(nb), 0, 0, 0, 0, 0, off) + nb)
        end = fh.tell()
        fh.write(struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(cd), len(cd), end - start, start, 0))
    zipfile.ZipFile(out).testzip()


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("layout")
    ap.add_argument("out", help=".usda or .usdz")
    ap.add_argument("--flat", action="store_true", help="a Mesh per item instead of instanced prototypes")
    ap.add_argument("--text", action="store_true", help=".usdz with the text layer even when usd-core is installed "
                                                        "(for readers that cannot read .usdc, such as three.js)")
    a = ap.parse_args(argv)
    L = json.loads(pathlib.Path(a.layout).read_text())
    L["_dev"] = {d["id"]: d for d in L.get("devices") or []}
    text, info = build(L, flat=a.flat)
    out = pathlib.Path(a.out)
    if out.suffix == ".usdz":
        try:  # binary layer when usd-core is available
            if a.text:
                raise ImportError
            from pxr import Sdf
            lay = Sdf.Layer.CreateAnonymous(".usda")
            lay.ImportFromString(text)
            tmp = out.with_suffix(".tmp.usdc")
            lay.Export(str(tmp))
            files = [("hall.usdc", tmp.read_bytes())]
            tmp.unlink()
        except ImportError:
            files = [("hall.usda", text.encode())]
        usdz(files, out)
        info["layer"] = files[0][0]
    else:
        out.write_text(text)
    print(f"{info['racks']} racks, {info['items']} items, {info['prototypes']} prototypes"
          f"{' (flat)' if info['flat'] else ''} -> {out}")
    return info


if __name__ == "__main__":
    main()
