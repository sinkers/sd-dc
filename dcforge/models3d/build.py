#!/usr/bin/env python3
"""Build the 3D model of one or more equipment items from their specs (TOOLKIT.md section 6).

    python3 models3d/build.py [--data DIR] nvidia-dgx-b300 [more ids or spec paths]
    python3 models3d/build.py [--data DIR] --all [--no-render] [--no-step]
    python3 models3d/build.py [--data DIR] --index          # rebuild index.json only

Pipeline per item: specs/<id>.yaml (+ the equipment model file it names) -> lib/spec.py resolves a flat feature
table (arrays expanded, connector default sizes, ears) -> `freecadcmd fc_build.py` builds the solid (body with
recessed port pockets, PSU/fan/drive modules, buttons, LEDs, labels, liquid connectors), one named object per
feature -> <id>/model.step and <id>/model.glb (node `feat:<face>:<feature-id>`, metres, Y up, origin front-bottom-
left, front toward -Z; repeated features share a mesh) -> <id>/model.json -> <id>/front.png, rear.png (annotated
elevations, numbered callouts, legend with position and tolerance) -> <id>/3d-front.png, 3d-rear.png (+ io close-up).

Specs with `chassis: rack` generate a rack frame (posts, beams, EIA-310 rails, side panels) from chassis_params.
Specs with `assembly:` (rack-scale systems such as GB300 NVL72) are composed from already built items with
lib/glbw.Composer; their STEP is not merged (use the item STEPs).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
if "--data" in sys.argv:  # must be known before lib/spec.py is imported
    i = sys.argv.index("--data")
    os.environ["DCFORGE_DATA"] = str(Path(sys.argv[i + 1]).resolve())
    del sys.argv[i:i + 2]
import spec as S  # noqa: E402
from glbw import Composer, FRAME_NOTE  # noqa: E402
import render  # noqa: E402

DATA = Path(S.M3D)          # <data>/catalogue/models3d: specs in, models out
SPECS = DATA / "specs"
U = 44.45


# ---------------------------------------------------------------- rack frame generator
def rack_solids(R):
    p = R["chassis_params"]
    W, D, H = R["W"], R["D"], R["H"]
    u = int(p.get("u", 48))
    z0 = float(p.get("u1_z_mm", 90.0))
    rf = float(p.get("rail_front_y_mm", 120.0))
    rr = float(p.get("rail_rear_y_mm", rf + 780.0))
    post = float(p.get("post_mm", 45.0))
    frame = (0.12, 0.12, 0.13, 1)
    rail = (0.55, 0.55, 0.58, 1)
    glass = (0.35, 0.37, 0.40, 0.16)
    s = []
    for nm, x, y in (("post-fl", 0, 0), ("post-fr", W - post, 0), ("post-rl", 0, D - post), ("post-rr", W - post, D - post)):
        s.append({"id": nm, "kind": "frame", "box": [x, y, 0, x + post, y + post, H], "colour": frame})
    for nm, zb in (("base", 0), ("top", H - post)):
        s.append({"id": f"{nm}-front", "kind": "frame", "box": [post, 0, zb, W - post, post, zb + post], "colour": frame})
        s.append({"id": f"{nm}-rear", "kind": "frame", "box": [post, D - post, zb, W - post, D, zb + post], "colour": frame})
        s.append({"id": f"{nm}-left", "kind": "frame", "box": [0, post, zb, post, D - post, zb + post], "colour": frame})
        s.append({"id": f"{nm}-right", "kind": "frame", "box": [W - post, post, zb, W, D - post, zb + post], "colour": frame})
    s.append({"id": "roof", "kind": "panel", "box": [0, 0, H - 2, W, D, H], "colour": glass})
    xo = W / 2 - 225.0            # EIA-310: 450 mm between rails, 482.6 mm across the flanges (465.1 hole pitch)
    top_u = z0 + u * U
    for nm, y in (("front", rf), ("rear", rr)):
        s.append({"id": f"rail-{nm}-left", "kind": "rail", "box": [xo - 16.3, y, z0, xo, y + 20, top_u], "colour": rail})
        s.append({"id": f"rail-{nm}-right", "kind": "rail", "box": [W - xo, y, z0, W - xo + 16.3, y + 20, top_u], "colour": rail})
        # rail struts to the side frame
        for zz in (z0, top_u - 30):
            s.append({"id": f"strut-{nm}-l-{int(zz)}", "kind": "frame", "box": [post, y, zz, xo - 16.3, y + 20, zz + 30], "colour": frame})
            s.append({"id": f"strut-{nm}-r-{int(zz)}", "kind": "frame", "box": [W - xo + 16.3, y, zz, W - post, y + 20, zz + 30], "colour": frame})
    if p.get("side_panels", True):
        s.append({"id": "side-left", "kind": "panel", "box": [0, post, post, 1.5, D - post, H - post], "colour": glass})
        s.append({"id": "side-right", "kind": "panel", "box": [W - 1.5, post, post, W, D - post, H - post], "colour": glass})
    # U marks on the front-left rail every 5 U (small white ticks)
    for k in range(1, u + 1, 5):
        zz = z0 + (k - 1) * U
        s.append({"id": f"u-mark-{k}", "kind": "u_mark", "label": f"U{k}", "box": [xo - 16.3, rf - 0.6, zz, xo - 8, rf, zz + 2],
                  "colour": (0.95, 0.95, 0.95, 1)})
    p.update({"u": u, "u1_z_mm": z0, "rail_front_y_mm": rf, "rail_rear_y_mm": rr, "opening_x0_mm": xo,
              "opening_w_mm": 450.0, "top_u_z_mm": top_u,
              "zero_u_channels": {"rear_left_x_mm": [post, xo - 16.3], "rear_right_x_mm": [W - xo + 16.3, W - post]}})
    return s


# ---------------------------------------------------------------- one item
def out_dir(eid):
    return DATA / eid


def spec_path(arg):
    p = Path(arg)
    if p.suffix == ".yaml" and p.exists():
        return p
    p = SPECS / f"{arg}.yaml"
    if not p.exists():
        raise SystemExit(f"no spec {p}")
    return p


def item_offset(frame_json, item_json, slot):
    """Device-frame mm translation of an item's origin inside a rack frame (SCHEMA.md 5.1 rack placement)."""
    rk = frame_json["rack"]
    W = item_json["bbox_mm"]["W"]
    if slot.get("x_mm") is not None:
        x = float(slot["x_mm"])
    else:
        x = frame_json["bbox_mm"]["W"] / 2 - W / 2
    y = slot.get("y_mm")
    if y is None:
        y = rk["rail_front_y_mm"] - float(item_json.get("flange_setback_mm") or 0.0)
    z = slot.get("z_mm")
    if z is None:
        z = rk["u1_z_mm"] + (float(slot["u"]) - 1) * U + 0.4
    return [round(float(x), 2), round(float(y), 2), round(float(z), 2)]


def build_assembly(R, args):
    a = R["assembly"]
    out = out_dir(R["id"])
    out.mkdir(parents=True, exist_ok=True)
    deps = [a["frame"]] + sorted({i["item"] for i in a["items"]})
    for d in deps:
        if not (out_dir(d) / "model.json").exists() or args.deps:
            build(d, args)
    fj = json.load(open(out_dir(a["frame"]) / "model.json"))
    cm = Composer()
    cm.extras = {"id": R["id"], "frame": FRAME_NOTE, "assembly": True}
    cm.place(cm.load(str(out_dir(a["frame"]) / "model.glb")), f"frame:{a['frame']}", (0, 0, 0),
             extras={"item": a["frame"], "kind": "rack_frame"})
    nodes = {f"frame:{a['frame']}": {"item": a["frame"], "kind": "rack_frame", "bbox_mm": fj["bbox_mm"]["box"]}}
    placed = []
    for k, s in enumerate(a["items"]):
        ij = json.load(open(out_dir(s["item"]) / "model.json"))
        t = item_offset(fj, ij, s)
        rot = None
        if s.get("rot_deg"):
            import glbw
            rot = glbw.quat_z(float(s["rot_deg"]))
        name = f"item:{s.get('name') or s['item'] + '-' + str(k + 1)}"
        ex = {"item": s["item"], "u": s.get("u"), "ru": ij.get("ru"), "role": s.get("role"), "label": s.get("label")}
        ex = {a_: b for a_, b in ex.items() if b is not None}
        cm.place(cm.load(str(out_dir(s["item"]) / "model.glb")), name, t, rot, ex)
        bw, bd, bh = ij["bbox_mm"]["W"], ij["bbox_mm"]["D"], ij["bbox_mm"]["H"]
        nodes[name] = dict(ex, bbox_mm=[t[0], t[1], t[2], t[0] + bw, t[1] + bd, t[2] + bh], translation_mm=t)
        placed.append((s, ij, t))
    (out / "model.glb").write_bytes(cm.build())
    for f in ("model.step",):
        if (out / f).exists():
            (out / f).unlink()
    fW, fD, fH = fj["bbox_mm"]["W"], fj["bbox_mm"]["D"], fj["bbox_mm"]["H"]
    mj = base_json(R, fW, fD, fH)
    mj.update({"assembly": {"frame": a["frame"], "items": [{"item": s["item"], "name": s.get("name"), "u": s.get("u"),
                                                             "translation_mm": t, "lod": ij["lod"]} for s, ij, t in placed]},
               "nodes": nodes, "triangles": cm.triangles, "rack": fj.get("rack")})
    lods = [ij["lod"] for _, ij, _ in placed]
    mj["lod"] = min(lods + [R["lod"]])
    tols = [ij.get("tolerance_mm") for _, ij, _ in placed if ij.get("tolerance_mm") is not None]
    mj["tolerance_mm"] = max(tols) if tols else None
    mj["files"]["step"] = None
    mj["step_note"] = "assembly: use the item STEP files at the translations above"
    if not args.no_render:
        for face in ("front", "rear"):
            assembly_elevation(R, fj, placed, face, out / f"{face}.png")
            mj["files"][f"{face}_png"] = f"{face}.png"
        render.render_3d(out / "model.glb", [(out / "3d-front.png", "front", None, None), (out / "3d-rear.png", "rear", None, None),
                                             (out / "3d-front-straight.png", "front-straight", None, None),
                                             (out / "3d-side.png", "side", None, None)])
        mj["files"].update({"3d_front_png": "3d-front.png", "3d_rear_png": "3d-rear.png",
                            "3d_front_straight_png": "3d-front-straight.png", "3d_side_png": "3d-side.png"})
    json.dump(mj, open(out / "model.json", "w"), indent=1, default=str)
    print(f"{R['id']}: assembly of {len(placed)} items, {(out / 'model.glb').stat().st_size / 1e6:.2f} MB")


def assembly_elevation(R, fj, placed, face, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    fW, fH = fj["bbox_mm"]["W"], fj["bbox_mm"]["H"]
    rk = fj["rack"]
    fig = plt.figure(figsize=(9, 15))
    ax = fig.add_axes([0.06, 0.03, 0.62, 0.93])
    ax.add_patch(Rectangle((0, 0), fW, fH, fc="#2a2b2e", ec="#000", lw=1))
    ax.add_patch(Rectangle((rk["opening_x0_mm"], rk["u1_z_mm"]), 450, rk["u"] * U, fc="#4a4c50", ec="#000", lw=0.5))
    for k in range(1, rk["u"] + 1):
        ax.text(rk["opening_x0_mm"] - 18, rk["u1_z_mm"] + (k - 0.5) * U, str(k), fontsize=4.5, color="#ddd", ha="right", va="center")
    legend = []
    for n, (s, ij, t) in enumerate(placed, 1):
        rj = json.load(open(out_dir(s["item"]) / "resolved.json"))
        W, H = rj["W"], rj["H"]
        x0 = t[0] if face == "front" else fW - t[0] - W
        if t[1] > fj["bbox_mm"]["D"] * 0.6 and face == "front":
            continue   # rear-mounted 0U item, not visible from the front
        ax.add_patch(Rectangle((x0, t[2]), W, H, fc="#c9cbd0", ec="#222", lw=0.6, zorder=1))
        fc = rj["faces"].get(face) or {}
        render.draw_face(ax, fc.get("features") or [], fc.get("zones") or [], x0, t[2], numbers=False)
        ax.text(fW + 8, t[2] + H / 2, f"{n}", fontsize=6, va="center", color="#b00020", fontweight="bold")
        legend.append(f"{n:>2} U{s.get('u', '-')}: {s.get('name') or ''} {rj['model']} (LOD {ij['lod']})")
    ax.set_xlim(-30, fW + 40)
    ax.set_ylim(-10, fH + 10)
    ax.set_aspect("equal")
    ax.set_title(f"{R['model']}: {face}, as seen facing it (mm)", fontsize=9)
    ax.tick_params(labelsize=6)
    lx = fig.add_axes([0.70, 0.03, 0.29, 0.93])
    lx.axis("off")
    lx.text(0, 1, "\n".join(legend), va="top", fontsize=5.2, family="monospace", transform=lx.transAxes)
    fig.savefig(path, dpi=150, bbox_inches="tight", pad_inches=0.1)
    plt.close(fig)


def base_json(R, W, D, H):
    return {
        "id": R["id"], "title": R["model"], "vendor": R.get("vendor"), "category": R.get("category"), "ru": R.get("ru"),
        "lod": R["lod"], "lod_note": R.get("lod_note"), "tolerance_mm": R.get("tolerance_mm"),
        "tolerance_min_mm": R.get("tolerance_min_mm"), "method": R.get("method"), "estimated": R.get("estimated"),
        "sources": R.get("sources"), "spec": R.get("spec"), "model_file": R.get("model_file"), "aliases": R.get("aliases"),
        "flange_setback_mm": R.get("flange_setback_mm"), "mount": R.get("mount"),
        "frame": FRAME_NOTE, "bbox_mm": {"W": W, "D": D, "H": H, "box": [0, 0, 0, W, D, H]},
        "generated": dt.date.today().isoformat(), "notes": R.get("notes"), "warnings": R.get("warnings"),
        "files": {"glb": "model.glb", "step": "model.step"},
    }


def build(arg, args):
    sp = spec_path(arg)
    R = S.resolve(str(sp))
    out = out_dir(R["id"])
    out.mkdir(parents=True, exist_ok=True)
    for w in R["warnings"]:
        print(f"  warning {R['id']}: {w}")
    json.dump(R, open(out / "resolved.json", "w"), indent=1, default=str)
    if R.get("assembly"):
        return build_assembly(R, args)
    fcR = dict(R)
    if R["chassis"] == "rack":
        fcR["solids"] = rack_solids(R)
        fcR["chassis"] = "none"
    tmp = out / "_fc.json"
    json.dump(fcR, open(tmp, "w"), default=str)
    env = dict(os.environ, EQ_JSON=str(tmp), EQ_OUT=str(out))
    if args.no_step:
        env["EQ_NO_STEP"] = "1"
    r = subprocess.run(["freecadcmd", str(HERE / "fc_build.py")], env=env, capture_output=True, text=True)
    if r.returncode or not (out / "_nodes.json").exists():
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit(f"{R['id']}: freecadcmd failed")
    tmp.unlink()
    nj = json.load(open(out / "_nodes.json"))
    (out / "_nodes.json").unlink()
    mj = base_json(R, R["W"], R["D"], R["H"])
    if R["chassis"] == "rack":
        mj["rack"] = fcR["chassis_params"]
    mj["nodes"] = nj["nodes"]
    mj["triangles"] = nj["triangles"]
    mj["feature_count"] = sum(len(f["features"]) for f in R["faces"].values())
    mj["faces"] = {k: {"method": v.get("method"), "tol_mm": v.get("tol_mm"), "figure": v.get("figure"),
                       "features": len(v["features"]), "zones": len(v["zones"])} for k, v in R["faces"].items()}
    if args.no_step and not (out / "model.step").exists():
        mj["files"]["step"] = None
    if not args.no_render:
        shots = []
        for face in ("front", "rear", "top"):
            fc = R["faces"].get(face)
            if fc and (fc["features"] or fc["zones"]):
                render.elevation_png(R, face, out / f"{face}.png")
                mj["files"][f"{face}_png"] = f"{face}.png"
        for face in ("front", "rear"):
            shots.append((out / f"3d-{face}.png", face, None, None))
            mj["files"][f"3d_{face}_png"] = f"3d-{face}.png"
            fc = R["faces"].get(face) or {}
            zs = [z for z in fc.get("zones") or [] if z.get("kind") in ("io_zone", "drive_zone")]
            if zs and R["W"] > 300:
                z = zs[0]
                X = z["x_mm"] if face == "front" else R["W"] - z["x_mm"]
                Y = 0 if face == "front" else R["D"]
                shots.append((out / f"3d-{face}-io.png", face, render.device_to_gltf(X, Y, z["y_mm"]), 0.55))
                mj["files"][f"3d_{face}_io_png"] = f"3d-{face}-io.png"
        render.render_3d(out / "model.glb", shots)
    json.dump(mj, open(out / "model.json", "w"), indent=1, default=str)
    print(f"{R['id']}: LOD {R['lod']}, {mj['feature_count']} features, tol {R.get('tolerance_min_mm')}-{R.get('tolerance_mm')} mm, "
          f"{nj['triangles']} tris, glb {(out / 'model.glb').stat().st_size / 1e6:.2f} MB")


def write_index():
    items = []
    for mjp in sorted(DATA.glob("*/model.json")):
        m = json.load(open(mjp))
        meth = m.get("method") or []
        status = "estimated" if m.get("estimated") or meth == ["estimate"] else (
            "mixed" if "estimate" in meth else "measured")
        if m.get("assembly"):
            status = "assembly"
        items.append({"id": m["id"], "title": m.get("title"), "vendor": m.get("vendor"), "category": m.get("category"),
                      "ru": m.get("ru"), "lod": m.get("lod"), "status": status, "tolerance_mm": m.get("tolerance_mm"),
                      "method": meth, "aliases": m.get("aliases") or [], "path": mjp.parent.name,
                      "glb": f"{mjp.parent.name}/model.glb",
                      "glb_bytes": (mjp.parent / "model.glb").stat().st_size if (mjp.parent / "model.glb").exists() else None,
                      "features": m.get("feature_count"), "generated": m.get("generated")})
    idx = {"schema": "sd-dc/models3d-index@0.1", "generated": dt.date.today().isoformat(), "frame": FRAME_NOTE,
           "contract": "ref-arch/TOOLKIT.md section 6", "items": items}
    json.dump(idx, open(DATA / "index.json", "w"), indent=1)
    print(f"index.json: {len(items)} models")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("items", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--index", action="store_true")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-step", action="store_true")
    ap.add_argument("--deps", action="store_true", help="rebuild assembly dependencies too")
    args = ap.parse_args()
    todo = list(args.items)
    if args.all:
        specs = sorted(SPECS.glob("*.yaml"))
        asm = [p for p in specs if "assembly:" in p.read_text()]
        todo = [str(p) for p in specs if p not in asm and not p.name.startswith("_")] + [str(p) for p in asm]
    for t in todo:
        build(t, args)
    write_index()


if __name__ == "__main__":
    main()
