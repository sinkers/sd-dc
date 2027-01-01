"""Load and validate sd-dc/equipment@0.2 model files (see ../SCHEMA.md)."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

CONF = {"published", "quoted", "distributor", "derived", "estimate", "allowance", "not_published"}
PLATFORMS = {"hgx-h100", "hgx-h200", "hgx-b200", "hgx-b300", "gb200-nvl72", "gb300-nvl72", "gb200-nvl4",
             "gb300-nvl4", "rtx-pro-6000-bse", "mgx-other", "none"}
COOLING = {"air", "dlc", "hybrid", "immersion", "passive"}
KINDS = {"port", "usb", "video", "serial", "power_inlet", "psu", "fan", "fan_zone", "drive_bay", "pcie_slot",
         "ocp_slot", "module_bay", "button", "led", "display", "label", "liquid_connector", "handle", "ear",
         "latch", "vent", "cable_exit", "ground_stud", "other", "io_zone", "psu_zone", "drive_zone", "zone"}
REQUIRED = ["schema", "id", "category", "vendor", "model", "confidence", "sources"]
RACK_MOUNTED = ("it.",)          # these take `ru`; plant (power.*, cooling.*) may leave it out
PHASE_MODES = {"3-phase", "1-phase", "dc"}
# Electrical port ratings under cable sizing's names (voltage_v, kva, ...); NetBox's maximum_draw_w still accepted.
PORT_NUMBERS = ("voltage_v", "kva", "kw", "current_a", "maximum_draw_w", "allocated_draw_w")


def load_categories(models_root):
    """The fixed category list from the data checkout that holds `models_root` (<data>/catalogue/models):
    <data>/schema/<VERSION>/categories.yaml. None when that file doesn't exist (an older dcforge-data)."""
    data = Path(models_root).resolve().parents[1]
    try:
        version = (data / "schema" / "VERSION").read_text().split()[0]
        doc = yaml.safe_load((data / "schema" / version / "categories.yaml").read_text())
    except (OSError, IndexError):
        return None
    return set(doc["categories"]), tuple(doc.get("rack_mounted_prefixes") or RACK_MOUNTED)


def val(x):
    """Unwrap a fact {v: ...}; return plain values unchanged."""
    if isinstance(x, dict) and "v" in x:
        return x["v"]
    return x


def conf_of(x, default=None):
    if isinstance(x, dict) and "v" in x:
        return x.get("conf", default)
    return default


def load(path):
    with open(path) as f:
        return yaml.safe_load(f)


def g(doc, dotted, default=None):
    """Get a dotted path, unwrapping facts on the way."""
    cur = doc
    for k in dotted.split("."):
        cur = val(cur)
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    cur = val(cur)
    return default if cur is None else cur


def lod_reached(doc):
    env = g(doc, "envelope_mm") or {}
    lod = 0
    if g(doc, "ru") is not None and env.get("d") and g(doc, "weight_kg") is not None and (
            g(doc, "power.nameplate_kw") is not None or g(doc, "power.rating_kw") is not None or g(doc, "category", "").startswith(("it.passive", "cooling.manifold"))):
        lod = 100
    faces = g(doc, "faces") or {}
    if lod >= 100 and g(doc, "physical.rack") and any((faces.get(f) or {}).get("zones") for f in faces):
        lod = 200
    feats = [ft for f in faces.values() if isinstance(f, dict) for ft in (f.get("features") or [])]
    if lod >= 200 and feats:
        tol = max((val(ft.get("tol_mm")) or (faces.get(ft.get("_face", ""), {}) or {}).get("tol_mm") or 99) for ft in feats) if feats else 99
        face_tols = [f.get("tol_mm", 99) for f in faces.values() if isinstance(f, dict) and f.get("features")]
        tol = max(face_tols + [val(ft.get("tol_mm")) or 0 for ft in feats])
        if tol <= 5:
            lod = 300
        if tol <= 2 and all(ft.get("orientation") is not None for ft in feats if ft.get("kind") in ("port", "power_inlet", "liquid_connector")):
            lod = 400
    return lod


def walk_conf(node, path, errors):
    if isinstance(node, dict):
        c = node.get("conf")
        if c is not None and c not in CONF:
            errors.append(f"{path}: conf '{c}' not in enum")
        for k, v in node.items():
            walk_conf(v, f"{path}.{k}", errors)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk_conf(v, f"{path}[{i}]", errors)


def validate(doc, path="", categories=None):
    """categories: (allowed set, rack-mounted prefixes) from load_categories, or None to skip the list check."""
    errors, warns = [], []
    if not isinstance(doc, dict):
        return [f"{path}: not a mapping"], []
    for k in REQUIRED:
        if k not in doc:
            errors.append(f"missing {k}")
    cat = val(doc.get("category")) or ""
    allowed, rack = categories if categories else (None, RACK_MOUNTED)
    if allowed is not None and cat not in allowed:
        errors.append(f"category '{cat}' is not in schema categories.yaml")
    if cat.startswith(rack) and "ru" not in doc:
        errors.append("missing ru (rack-mounted category)")
    if doc.get("confidence") not in CONF:
        errors.append(f"confidence '{doc.get('confidence')}' not in enum")
    if doc.get("platform") and doc["platform"] not in PLATFORMS:
        warns.append(f"platform '{doc['platform']}' not in known list")
    if doc.get("cooling_variant") and doc["cooling_variant"] not in COOLING:
        errors.append(f"cooling_variant '{doc['cooling_variant']}' not in enum")
    keys = {s.get("key") for s in doc.get("sources") or [] if isinstance(s, dict)}
    for s in doc.get("sources") or []:
        if not isinstance(s, dict) or not s.get("key"):
            errors.append("source without key")
        elif not s.get("url") and s.get("public", True):
            warns.append(f"source {s.get('key')} has no url")
    # src keys used anywhere must exist
    def chk(node, p):
        if isinstance(node, dict):
            src = node.get("src")
            if src is not None:
                for k in ([src] if isinstance(src, str) else src):
                    if k not in keys:
                        errors.append(f"{p}: src '{k}' not in sources")
            for k, v in node.items():
                if k != "sources":
                    chk(v, f"{p}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                chk(v, f"{p}[{i}]")
    chk(doc, "")
    walk_conf(doc, "", errors)
    # features and port cross-refs
    feat_ids = set()
    for fname, face in (doc.get("faces") or {}).items():
        if not isinstance(face, dict):
            continue
        for ft in (face.get("features") or []) + (face.get("zones") or []):
            fid = f"{fname}.{ft.get('id')}"
            if fid in feat_ids:
                errors.append(f"duplicate feature {fid}")
            feat_ids.add(fid)
            if ft.get("kind") and ft["kind"] not in KINDS:
                warns.append(f"feature {fid}: kind '{ft['kind']}' unknown")
            for c in ("x_mm", "y_mm"):
                if ft.get(c) is None:
                    errors.append(f"feature {fid}: no {c}")
    for lst in ("interfaces", "power_ports", "console_ports", "liquid_ports"):
        names = set()
        for p in doc.get(lst) or []:
            n = p.get("name")
            if n in names:
                errors.append(f"{lst}: duplicate name {n}")
            names.add(n)
            if p.get("feature") and p["feature"] not in feat_ids:
                errors.append(f"{lst}.{n}: feature {p['feature']} not found")
            if lst == "power_ports":
                for k in PORT_NUMBERS:
                    if k in p and val(p[k]) is not None and not isinstance(val(p[k]), (int, float)):
                        errors.append(f"power_ports.{n}: {k} must be a number, got {val(p[k])!r}")
                if p.get("phase_mode") is not None and val(p["phase_mode"]) not in PHASE_MODES:
                    errors.append(f"power_ports.{n}: phase_mode '{val(p['phase_mode'])}' not in {sorted(PHASE_MODES)}")
    return errors, warns


if __name__ == "__main__":
    for p in sys.argv[1:]:
        d = load(p)
        e, w = validate(d, p)
        print(p, "LOD", lod_reached(d), "errors", e, "warnings", w)
