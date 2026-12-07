"""Resolve a 3D-model spec (equipment/models3d/specs/<id>.yaml) against its equipment model file into the flat
feature table that fc_build.py turns into geometry.

Spec format (all positions in the face frame of SCHEMA.md section 5.1: mm, origin bottom-left of the body
outline as seen facing that face, x right, y up; feature x/y = centre of the visible outline):

    id: nvidia-dgx-b300                 # equipment id (= models/**.yaml id, or catalogue/equipment id)
    model_file: models/nvidia/dgx-b300.yaml   # optional; found by id otherwise
    title: "NVIDIA DGX B300 (AC)"       # optional display name
    lod: 300                            # LOD this spec claims; build checks it (300 needs every feature tol <= 5)
    body: {w_mm: 447, d_mm: 904.2, h_mm: 442, src: ..., note: ...}   # optional override of physical.body
    ears: {w_mm: 17.8, h_mm: 442, y_mm: 221, t_mm: 3}   # optional shorthand: two rack ears outside the body
    sources: [{key, title, url, date, accessed, kind}]
    faces:
      front:
        method: scaled-figure | dimensioned-drawing | rectified-photo | published-dimension | estimate
        tol_mm: 3
        figure: {url, ref, px_per_mm, scale_ref, check}
        zones:    [{id, kind: fan_zone|psu_zone|io_zone|drive_zone|zone, label, x_mm, y_mm, w_mm, h_mm}]
        features: [{id, kind, label, x_mm, y_mm, w_mm?, h_mm?, connector?, orient?, shape?, colour?, port?,
                    z_mm?, tol_mm?, conf?, note?}]
        arrays:   # repeated features, expanded to features: ids/labels use {n} (= start + i) and {i} (0-based)
          - {id: "osfp{n}", label: "OSFP {n}", kind: port, connector: osfp, n: 8, start: 1,
             x0: 100, y0: 50, dx: 25, dy: 0,        # first centre and pitch along the run
             cols: 8, row_dy: -16,                  # optional: wrap after `cols`, next row offset row_dy (row_dx)
             order: row-major | column-major,       # column-major: number down each column first
             port: "ib{i}", tol_mm: 3}
    assembly:    # rack-scale items only: placed sub-items (u = bottom U, 1-based) on top of a frame item
      frame: nvidia-nvl72-rack-frame
      items: [{item: nvidia-gb300-compute-tray, u: 10, name: "CT1"}, {item: ..., x_mm, y_mm, z_mm, rot_deg}]

`connector` gives a default outline (w x h, mm) from CONNECTORS when w_mm/h_mm are absent; `orient: vertical`
swaps it. Every default is an approximation of the connector standard's face opening and is marked as such.
"""
from __future__ import annotations

import copy
import glob
import os
import re

try:
    import yaml
except ImportError:  # freecadcmd interpreter: resolver not needed there
    yaml = None

HERE = os.path.dirname(os.path.abspath(__file__))
# Data (specs, equipment models) live in the dcforge-data checkout: $DCFORGE_DATA (or the default checkout).
_CODE = os.path.dirname(os.path.dirname(HERE))                      # dcforge/
REFARCH = os.path.abspath(os.environ.get("DCFORGE_DATA") or os.environ.get("REFARCH_DATA")
                          or os.path.join(_CODE, ".data", "dcforge-data"))   # data root
EQ = os.path.join(REFARCH, "catalogue")                             # holds models/ and equipment/
M3D = os.path.join(EQ, "models3d")                                  # specs/, <id>/ outputs, index.json

# Face outline (w x h mm, as installed horizontally) of common connectors and modules: approximate openings,
# from the standards' module dimensions plus cage walls. Used only when a spec gives no size.
CONNECTORS = {
    "osfp": (23.0, 14.0, "OSFP MSA module 22.58 x 13.0 mm; cage opening ~23 x 14"),
    "osfp-rhs": (23.0, 14.0, "OSFP-RHS module 22.58 x 9.6? cage as OSFP"),
    "qsfp": (19.5, 10.0, "QSFP28/QSFP112 module 18.35 x 8.5 mm (SFF-8661); cage ~19.5 x 10"),
    "qsfp112": (19.5, 10.0, "QSFP112 = QSFP form factor (SFF-8661)"),
    "qsfp28": (19.5, 10.0, "SFF-8661"),
    "qsfp-dd": (19.5, 10.0, "QSFP-DD module 18.35 x 8.5 mm"),
    "sfp": (14.2, 9.5, "SFP28 module 13.7 x 8.5 mm (SFF-8432); cage ~14.2 x 9.5"),
    "sfp28": (14.2, 9.5, "SFF-8432"),
    "rj45": (15.0, 13.5, "RJ45 jack housing ~15 x 13.5 mm (8P8C opening 11.7 x 8.5)"),
    "usb-a": (14.0, 6.5, "USB-A receptacle 12.5 x 5.1 mm opening + shell"),
    "usb-c": (9.0, 3.5, "USB-C receptacle 8.34 x 2.56 mm + shell"),
    "mini-dp": (8.0, 5.0, "Mini DisplayPort receptacle 7.4 x 4.6 mm"),
    "vga": (17.0, 8.5, "DE-15 shell (size E) 16.9 x 8.3 mm"),
    "db9": (17.0, 8.5, "DE-9 shell (size E) 16.9 x 8.3 mm"),
    "c20": (31.0, 24.0, "IEC 60320 C20 inlet face, approx."),
    "c14": (27.0, 20.0, "IEC 60320 C14 inlet face, approx."),
    "c13": (24.0, 19.0, "IEC 60320 C13 outlet face, approx."),
    "c19": (30.0, 22.0, "IEC 60320 C19 outlet face, approx."),
    "uqd04": (25.0, 25.0, "UQD04 (OCP UQD 1/4 in) body dia approx. 25 mm"),
    "uqd06": (30.0, 30.0, "UQD06 body dia approx. 30 mm"),
    "uqd08": (35.0, 35.0, "UQD08 body dia approx. 35 mm"),
    "nvqd": (22.0, 22.0, "NVIDIA NVQD blind-mate QD, approx."),
    "e1s": (33.0, 9.5, "E1.S 9.5 mm carrier face approx. (SFF-TA-1006 31.5 mm wide)"),
    "e1s-15": (33.0, 15.0, "E1.S 15 mm"),
    "e3s": (78.0, 8.0, "E3.S 1T carrier face approx. (SFF-TA-1008 76 mm)"),
    "u2": (70.0, 15.5, "2.5 in 15 mm drive carrier face approx."),
    "m2": (25.0, 6.0, "M.2 carrier, approx."),
    "led": (3.0, 3.0, "3 mm LED"),
    "button": (8.0, 8.0, "push button, approx."),
}

KIND_DEFAULT = {"led": (3, 3), "button": (8, 8), "label": (20, 8), "latch": (6, 12), "other": (6, 6),
                "usb": (14, 6.5), "video": (17, 8.5), "serial": (17, 8.5)}


def val(x):
    return x["v"] if isinstance(x, dict) and "v" in x else x


def find_model_file(eid):
    for p in glob.glob(os.path.join(EQ, "models", "**", "*.yaml"), recursive=True):
        try:
            with open(p) as f:
                head = f.read(400)
        except OSError:
            continue
        m = re.search(r"^id:\s*(\S+)", head, re.M)
        if m and m.group(1).strip("'\"") == eid:
            return p
    p = os.path.join(REFARCH, "catalogue", "equipment", eid + ".yaml")
    return p if os.path.exists(p) else None


def fmt(s, n, i, extra=None):
    if not isinstance(s, str):
        return s
    d = {"n": n, "i": i}
    d.update(extra or {})
    try:
        return s.format(**d)
    except (KeyError, IndexError, ValueError):
        return s


def expand_array(a):
    out = []
    n = int(a["n"])
    start = int(a.get("start", 1))
    cols = int(a.get("cols", n))
    rows = -(-n // cols)
    order = a.get("order", "row-major")
    skip = set(a.get("skip", []))
    keys = {k: v for k, v in a.items() if k not in ("n", "start", "x0", "y0", "dx", "dy", "cols", "row_dx", "row_dy",
                                                     "order", "skip", "id", "label", "port", "labels")}
    for i in range(n):
        if order == "column-major":
            c, r = divmod(i, rows)
        else:
            r, c = divmod(i, cols)
        x = a["x0"] + c * a.get("dx", 0) + r * a.get("row_dx", 0)
        y = a["y0"] + c * a.get("dy", 0) + r * a.get("row_dy", 0)
        num = start + i
        if num in skip:
            continue
        f = copy.deepcopy(keys)
        f["id"] = fmt(a["id"], num, i)
        f["label"] = a["labels"][i] if a.get("labels") else fmt(a.get("label", a["id"]), num, i)
        if a.get("port"):
            f["port"] = fmt(a["port"], num, i)
        f["x_mm"], f["y_mm"] = round(x, 2), round(y, 2)
        out.append(f)
    return out


def size_of(f):
    w, h = val(f.get("w_mm")), val(f.get("h_mm"))
    note = None
    if w is None or h is None:
        c = (f.get("connector") or "").lower()
        if c in CONNECTORS:
            cw, ch, note = CONNECTORS[c]
        else:
            cw, ch = KIND_DEFAULT.get(f.get("kind"), (6, 6))
        if f.get("orient") == "vertical":
            cw, ch = ch, cw
        w = cw if w is None else w
        h = ch if h is None else h
    return float(w), float(h), note


EIA_W = 482.6     # EIA-310 panel width: nothing on a 19in rack item may stand wider than this


def eia_fit(eid, W, H, feats, spec, model, fc, warnings):
    """Rack-mount rule (TOOLKIT.md 6, rack assembly): the item is centred between the rails and its front plane
    sits on the front mounting plane, so ears/handles must stay within the 482.6 mm panel width and ears are flat
    flanges (<= 3 mm proud). Clamps ear/handle features that exceed it (noting it on the feature) and adds generic
    EIA flanges to rack items narrower than the panel that have none."""
    mount = str(spec.get("mount") or model.get("mount") or "rack")
    ru = val(spec.get("ru", model.get("ru")))
    if mount != "rack" or not ru or W >= EIA_W - 0.5 or spec.get("eia_fit") is False:
        return feats
    lim = (EIA_W - W) / 2
    has_ear = False
    for f in feats:
        k = f.get("kind")
        if k not in ("ear", "handle"):
            continue
        x0, x1 = f["x_mm"] - f["w_mm"] / 2, f["x_mm"] + f["w_mm"] / 2
        if k == "ear":
            has_ear = True
            new = (-lim, 0.0) if f["x_mm"] < W / 2 else (W, W + lim)
            if f.get("z_mm") is not None and float(f["z_mm"]) > 3:
                f["z_mm"] = 3.0
        else:
            new = (max(x0, -lim), min(x1, W + lim))
            if new[1] - new[0] < 4:                 # handle entirely outside: put it on the ear
                new = (-lim, 0.0) if f["x_mm"] < W / 2 else (W, W + lim)
        if abs(new[0] - x0) > 0.05 or abs(new[1] - x1) > 0.05:
            f["note"] = ((f.get("note") or "") + f" [x {x0:.1f}..{x1:.1f} clamped to the EIA-310 482.6 mm panel width "
                         f"so the item sits between the rails]").strip()
            f["x_mm"], f["w_mm"] = round((new[0] + new[1]) / 2, 2), round(new[1] - new[0], 2)
    if not has_ear and lim > 2:
        for side, x in (("left", -lim / 2), ("right", W + lim / 2)):
            feats.append({"id": f"ear-{side}", "kind": "ear", "label": f"Rack ear ({side}, generic EIA-310 flange)",
                          "x_mm": round(x, 2), "y_mm": H / 2, "w_mm": round(lim, 2), "h_mm": H, "z_mm": 3.0,
                          "tol_mm": 5, "conf": "estimate", "method": fc.get("method"),
                          "note": "ears not in the measured figure; drawn as flanges to the 482.6 mm panel width"})
    return feats


def resolve(spec_path):
    spec = yaml.safe_load(open(spec_path))
    eid = spec["id"]
    mf = spec.get("model_file")
    mf = os.path.join(EQ, mf) if mf else find_model_file(eid)
    model = yaml.safe_load(open(mf)) if mf and os.path.exists(mf) else {}
    phys = model.get("physical") or {}
    body = dict(phys.get("body") or {})
    env = model.get("envelope_mm") or {}
    if isinstance(env, dict) and "v" in env:
        env = {}
    sb = spec.get("body") or {}
    W = val(sb.get("w_mm")) or val(body.get("w_mm")) or env.get("w")
    D = val(sb.get("d_mm")) or val(body.get("d_mm")) or env.get("d") or model.get("depth_mm")
    H = val(sb.get("h_mm")) or val(body.get("h_mm")) or env.get("h")
    if W is None or D is None or H is None:
        raise SystemExit(f"{eid}: body w/d/h unknown (give body: in the spec)")
    W, D, H = float(W), float(D), float(H)
    warnings = []
    faces = {}
    src_faces = spec.get("faces")
    if src_faces is None:
        src_faces = {k: v for k, v in (model.get("faces") or {}).items() if isinstance(v, dict) and v.get("features")}
    for fname, fc in (src_faces or {}).items():
        feats = list(copy.deepcopy(fc.get("features") or []))
        for a in fc.get("arrays") or []:
            feats += expand_array(a)
        seen = set()
        for f in feats:
            if f["id"] in seen:
                raise SystemExit(f"{eid}: duplicate feature id {fname}.{f['id']}")
            seen.add(f["id"])
            w, h, note = size_of(f)
            f["w_mm"], f["h_mm"] = round(w, 2), round(h, 2)
            f["x_mm"], f["y_mm"] = float(val(f["x_mm"])), float(val(f["y_mm"]))
            if note and "size_note" not in f:
                f["size_note"] = "outline from connector standard: " + note
            f.setdefault("tol_mm", fc.get("tol_mm"))
            f.setdefault("method", fc.get("method"))
            fw = W if fname in ("front", "rear") else (D if fname in ("left", "right") else W)
            fh = H if fname in ("front", "rear", "left", "right") else D
            if f.get("kind") not in ("ear", "handle") and not f.get("on_ear") and not (
                    -0.5 <= f["x_mm"] - w / 2 and f["x_mm"] + w / 2 <= fw + 0.5 and -0.5 <= f["y_mm"] - h / 2
                    and f["y_mm"] + h / 2 <= fh + 0.5):
                warnings.append(f"{fname}.{f['id']} outside the {fname} face outline")
        if spec.get("ears") and fname == "front":
            e = spec["ears"]
            ew = float(e.get("w_mm", 17.8))
            eh = float(e.get("h_mm", H))
            ey = float(e.get("y_mm", eh / 2))
            for side, x in (("left", -ew / 2), ("right", W + ew / 2)):
                if not any(f["id"] == f"ear-{side}" for f in feats):
                    feats.append({"id": f"ear-{side}", "kind": "ear", "label": f"Rack ear ({side})", "x_mm": round(x, 2),
                                  "y_mm": ey, "w_mm": ew, "h_mm": eh, "z_mm": float(e.get("t_mm", 3)),
                                  "tol_mm": e.get("tol_mm", fc.get("tol_mm")), "method": fc.get("method")})
        if fname == "front":
            feats = eia_fit(eid, W, H, feats, spec, model, fc, warnings)
        zones = copy.deepcopy(fc.get("zones") or [])
        faces[fname] = {k: fc.get(k) for k in ("method", "tol_mm", "figure", "src", "conf", "note")}
        faces[fname]["features"] = feats
        faces[fname]["zones"] = zones
    tols = [float(f["tol_mm"]) for fc in faces.values() for f in fc["features"] if f.get("tol_mm") is not None]
    methods = sorted({fc.get("method") for fc in faces.values() if fc.get("method")})
    lod = spec.get("lod", 200)
    feats_all = [f for fc in faces.values() for f in fc["features"]]
    if lod >= 300 and not spec.get("assembly") and (not feats_all or max(tols or [99]) > 5):
        warnings.append(f"claims LOD {lod} but max feature tolerance {max(tols or [99])} mm > 5 or no features")
    srcs = list(spec.get("sources") or [])
    keys = {s.get("key") for s in srcs}
    for s in model.get("sources") or []:
        if s.get("key") not in keys:
            srcs.append({k: s.get(k) for k in ("key", "title", "url", "date", "accessed", "kind") if s.get(k)})
    return {
        "id": eid, "spec": os.path.relpath(spec_path, REFARCH), "model_file": os.path.relpath(mf, REFARCH) if mf else None,
        "vendor": spec.get("vendor") or model.get("vendor"), "model": spec.get("title") or model.get("model") or eid,
        "category": spec.get("category") or model.get("category"), "ru": val(spec.get("ru", model.get("ru"))),
        "W": W, "D": D, "H": H, "faces": faces, "lod": lod, "lod_note": spec.get("lod_note"),
        "tolerance_mm": max(tols) if tols else None, "tolerance_min_mm": min(tols) if tols else None,
        "method": methods, "sources": srcs, "spec_sources": [s.get("key") for s in spec.get("sources") or []],
        "aliases": sorted(set((spec.get("aliases") or []) + [a for a in (model.get("aliases") or []) if isinstance(a, str)])),
        "chassis": spec.get("chassis", "box"), "chassis_params": spec.get("chassis_params") or {},
        "assembly": spec.get("assembly"), "colour": spec.get("colour"), "notes": spec.get("notes"),
        "estimated": spec.get("estimated"), "warnings": warnings,
        "flange_setback_mm": val(((phys.get("rack") or {}).get("flange_setback_mm"))) or spec.get("flange_setback_mm"),
        "mount": spec.get("mount") or model.get("mount"),
    }
