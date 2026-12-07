#!/usr/bin/env python3
"""Assemble rack (or whole-hall) GLBs from the item models in equipment/models3d (TOOLKIT.md section 6).

    ~/.venvs/xl/bin/python equipment/models3d/build_rack.py out/<name>/layout.json --rack C01 [--out C01.glb] [--render]
    ~/.venvs/xl/bin/python equipment/models3d/build_rack.py out/<name>/layout.json --hall [--out hall.glb]

* Rack frame: generic-rack-<rack_u>u-<w>x<d> (w/d from hall.rack_w_mm/rack_d_mm, else 600 x 1200).
* Each slot is placed at its U (device origin = rack opening centred, front rail plane - flange setback, U bottom
  + 0.4 mm). Items are matched to models by id or alias (index.json); items without a model become a grey box of
  their catalogue envelope (node extras `fallback: true`), so the rack is always complete.
* Free U positions not listed in the layout (layout@0.1) are filled with generic 1U blanking panels; layout@0.2
  lists blanks itself (equipment blank-1u / blank-2u).
* 0U items (rack PDUs, manifolds) go in the rear vertical channels, alternating left/right; their positions are
  INDICATIVE (the layout does not position them).
* --hall: every rack at racks[].position {x_mm, y_mm, rot_deg} (layout@0.2); without positions the racks are laid
  out in one indicative row (noted in the root extras). Racks of the same type share all meshes.
Output GLB: metres, Y up, origin = rack (hall) front-bottom-left, front toward -Z (same frame as the item GLBs);
nodes `rack:<id>` > `item:<device>` > the item's own `feat:<face>:<id>` nodes.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
if "--data" in sys.argv:
    _i = sys.argv.index("--data")
    os.environ["DCFORGE_DATA"] = str(Path(sys.argv[_i + 1]).resolve())
    del sys.argv[_i:_i + 2]
import spec as _S  # noqa: E402
DATA = Path(_S.M3D)          # built item GLBs and model.json live in the data checkout
from glbw import Composer, FRAME_NOTE, box_tris, quat_z  # noqa: E402

U = 44.45
FALLBACK_COL = {"it.gpu": (0.18, 0.49, 0.31, 1), "network": (0.12, 0.44, 0.70, 1), "power": (0.64, 0.2, 0.2, 1),
                "cooling": (0.16, 0.54, 0.6, 1), "storage": (0.69, 0.42, 0.12, 1), "passive": (0.25, 0.25, 0.25, 1)}


def load_index():
    idx = json.load(open(DATA / "index.json"))
    m = {}
    for it in idx["items"]:
        for k in [it["id"]] + (it.get("aliases") or []):
            m.setdefault(k, it["path"])
    return m


class RackBuilder:
    def __init__(self, layout, cm):
        self.L, self.cm = layout, cm
        self.models = load_index()
        self.box_cache = {}
        self.stats = {"modelled": 0, "fallback": 0, "blank_filled": 0}
        hall = layout.get("hall") or {}
        self.rw = int(hall.get("rack_w_mm") or 600)
        self.rd = int(hall.get("rack_d_mm") or 1200)

    def model_json(self, eq):
        p = self.models.get(eq)
        if not p:
            return None
        return json.load(open(DATA / p / "model.json"))

    def frame_for(self, rack):
        u = int(rack.get("rack_u") or 48)
        u = 42 if u <= 42 else 48
        fid = f"generic-rack-{u}u-{self.rw if self.rw in (600, 800) else 600}x{self.rd if self.rd == 1200 else 1200}"
        return fid, json.load(open(DATA / fid / "model.json"))

    def catalogue_dims(self, eq, ru):
        e = (self.L.get("equipment") or {}).get(eq) or {}
        env = e.get("envelope_mm") or {}
        w = env.get("w") or 447.0
        d = env.get("d") or e.get("depth_mm") or 750.0
        h = env.get("h") or max(ru, 1) * U - 0.8
        return float(w), float(d), float(h), e.get("category") or ""

    def box(self, w, d, h, cat):
        col = next((c for k, c in FALLBACK_COL.items() if k in cat), (0.6, 0.6, 0.58, 1))
        key = (round(w), round(d), round(h), col)
        if key not in self.box_cache:
            pos, nrm = box_tris(0, 0, 0, w, d, h)
            self.box_cache[key] = self.cm.add_mesh(f"box:{key[0]}x{key[1]}x{key[2]}", pos, nrm, col)
        return self.box_cache[key]

    def place_item(self, parent, fj, eq, name, u, ru, extras, zero_u_slot=None):
        mj = self.model_json(eq)
        rk = fj["rack"]
        FW, FD = fj["bbox_mm"]["W"], fj["bbox_mm"]["D"]
        ex = dict(extras, equipment=eq)
        if zero_u_slot is not None:
            side, k = zero_u_slot
            if mj:
                w, d, h = mj["bbox_mm"]["W"], mj["bbox_mm"]["D"], mj["bbox_mm"]["H"]
            else:
                w, d, h, _ = self.catalogue_dims(eq, 0)
                w, d, h = min(w, 60), min(d, 80), min(h, 1900) if h > 100 else 1800
            ch = rk["zero_u_channels"]["rear_left_x_mm" if side == 0 else "rear_right_x_mm"]
            cx = (ch[0] + ch[1]) / 2
            y_rear = FD - 50 - k * (d + 15)
            z = rk["u1_z_mm"]
            # rotate 180 deg about Z so the item's own front (outlets) faces the rack rear
            t = [cx + w / 2, y_rear, z]
            ex.update({"zero_u": True, "position": "indicative"})
            rot = quat_z(180)
        else:
            rot = None
            if mj:
                w = mj["bbox_mm"]["W"]
                t = [FW / 2 - w / 2, rk["rail_front_y_mm"] - float(mj.get("flange_setback_mm") or 0), rk["u1_z_mm"] + (u - 1) * U + 0.4]
            else:
                w, d, h, _ = self.catalogue_dims(eq, ru)
                t = [FW / 2 - w / 2, rk["rail_front_y_mm"], rk["u1_z_mm"] + (u - 1) * U + 0.4]
        t = [round(v, 2) for v in t]
        if mj:
            h = self.cm.load(str(DATA / mj["id"] / "model.glb"))
            self.cm.place(h, name, t, rot, dict(ex, lod=mj.get("lod"), model=mj["id"]), parent)
            self.stats["modelled"] += 1
        else:
            w, d, hh, cat = self.catalogue_dims(eq, ru)
            if zero_u_slot is not None:
                w, d, hh = min(w, 60), min(d, 80), (hh if hh > 100 else 1800)
            g = self.cm.add_node(name, None, t, rot, dict(ex, fallback=True, lod=100), parent)
            self.cm.add_node(f"box:{eq}", self.box(w, d, hh, cat), None, None, {"fallback": True}, g)
            self.stats["fallback"] += 1

    def rack(self, rack, translation=(0, 0, 0), rotation=None, parent=None):
        # a rack-scale system (assembly, e.g. GB300 NVL72) in a slot becomes the rack itself: its own frame and
        # trays are used, and the layout's other slots replace whatever the assembly has at those U (blanks, ToRs)
        rs = [(s, self.model_json(s["equipment"])) for s in rack.get("slots") or []]
        asm = next(((s, m) for s, m in rs if m and m.get("assembly")), None)
        if asm:
            fid, fj = asm[1]["id"], {"rack": asm[1]["rack"], "bbox_mm": asm[1]["bbox_mm"]}
        else:
            fid, fj = self.frame_for(rack)
        top = self.cm.add_node(f"rack:{rack['id']}", None, translation, rotation,
                               {"rack": rack["id"], "type": rack.get("type") or rack.get("template"), "frame": fid,
                                "title": rack.get("title")}, parent)
        other_u = {u for s, m in rs if not (asm and s is asm[0])
                   for u in range(int(s["u"]), int(s["u"]) + int(s.get("ru") or 1))}
        skip = (lambda n: (n.get("extras") or {}).get("u") in other_u) if asm else None
        self.cm.place(self.cm.load(str(DATA / fid / "model.glb")), f"frame:{fid}", (0, 0, 0), None, {"frame": fid}, top,
                      skip=skip)
        used = set()
        if asm:
            used.update(range(1, fj["rack"]["u"] + 1))     # the assembly fills its own U (blanks included)
            self.stats["modelled"] += 1
        for s in rack.get("slots") or []:
            u, ru = int(s["u"]), int(s.get("ru") or 1)
            if asm and s is asm[0]:
                continue
            used.update(range(u, u + ru))
            nm = f"item:{s.get('device') or rack['id'] + '-U' + str(u)}"
            self.place_item(top, fj, s["equipment"], nm, u, ru, {"u": u, "ru": ru, "role": s.get("role"),
                                                                    "device": s.get("device")})
        if self.fill_blanks:
            for u in range(1, fj["rack"]["u"] + 1):
                if u not in used and u <= int(rack.get("rack_u") or fj["rack"]["u"]):
                    self.place_item(top, fj, "generic-blanking-panel-1u", f"item:{rack['id']}-U{u}-blank", u, 1,
                                    {"u": u, "ru": 1, "role": "blank", "filled_by": "build_rack"})
                    self.stats["blank_filled"] += 1
        sides = [0, 0]
        for k, z in enumerate(rack.get("zero_u") or []):
            side = k % 2
            self.place_item(top, fj, z["equipment"], f"item:{z.get('device') or rack['id'] + '-0U-' + str(k + 1)}",
                            None, 0, {"role": z.get("role"), "device": z.get("device")}, (side, sides[side]))
            sides[side] += 1
        return fj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("layout")
    ap.add_argument("--rack", action="append", help="rack id (repeatable)")
    ap.add_argument("--hall", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--no-fill-blanks", action="store_true")
    ap.add_argument("--lean", action="store_true", help="drop feature-node extras (smaller hall files; default with --hall)")
    ap.add_argument("--render", action="store_true", help="also write <out>-front.png / -rear.png")
    a = ap.parse_args()
    L = json.load(open(a.layout))
    cm = Composer()
    cm.lean = a.lean or a.hall
    rb = RackBuilder(L, cm)
    rb.fill_blanks = not a.no_fill_blanks and not str(L.get("schema", "")).endswith("0.2")
    racks = {r["id"]: r for r in L["racks"]}
    if a.hall:
        pos_known = all(r.get("position") for r in L["racks"])
        x = 0.0
        for r in L["racks"]:
            p = r.get("position") or {}
            if pos_known:
                t, rot = [p.get("x_mm", 0), p.get("y_mm", 0), 0], (quat_z(float(p.get("rot_deg") or 0)) if p.get("rot_deg") else None)
            else:
                t, rot = [x, 0, 0], None
                x += rb.rw
            rb.rack(r, t, rot)
        cm.extras = {"layout": a.layout, "frame": FRAME_NOTE.replace("of the body", "of the hall"),
                     "positions": "layout racks[].position" if pos_known else "INDICATIVE single row (layout has no positions)"}
        out = Path(a.out or Path(a.layout).with_name("hall.glb"))
    else:
        ids = a.rack or [L["racks"][0]["id"]]
        x = 0.0
        for rid in ids:
            rb.rack(racks[rid], [x, 0, 0])
            x += rb.rw + 200
        cm.extras = {"layout": a.layout, "racks": ids, "frame": FRAME_NOTE.replace("of the body", "of the rack")}
        out = Path(a.out or Path(a.layout).with_name(f"rack-{'-'.join(ids)}.glb"))
    out.write_bytes(cm.build())
    print(f"{out}: {out.stat().st_size / 1e6:.2f} MB, {len(cm.nodes)} nodes, {len(cm.meshes)} meshes, {rb.stats}")
    if a.render:
        import render
        render.render_3d(out, [(out.with_suffix("").as_posix() + "-front.png", "front", None, None),
                               (out.with_suffix("").as_posix() + "-rear.png", "rear", None, None),
                               (out.with_suffix("").as_posix() + "-front-straight.png", "front-straight", None, None),
                               (out.with_suffix("").as_posix() + "-side.png", "side", None, None)])


if __name__ == "__main__":
    main()
