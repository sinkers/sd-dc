#!/usr/bin/env python3
"""Build data/comparison.yaml and the self-contained filterable HTML comparison from every model file.

    python3 tools/build_comparison.py [--html reports/2026-12-07-server-options-comparison.html]

Each cell carries value, confidence and source key, resolved with section-level defaults (SCHEMA.md 1.1).
"""
import argparse
import datetime
import html
import json
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from schema import load, lod_reached, validate

import _data  # noqa: E402
from refarch import paths  # noqa: E402
ROOT = _data.cat()   # <data>/catalogue (models/ under it)

PLATFORM_ORDER = ["hgx-h100", "hgx-h200", "hgx-b200", "hgx-b300", "gb200-nvl72", "gb300-nvl72", "gb200-nvl4", "gb300-nvl4",
                  "rtx-pro-6000-bse", "mgx-other", "none"]
PLATFORM_NAME = {"hgx-h100": "HGX H100", "hgx-h200": "HGX H200", "hgx-b200": "HGX B200", "hgx-b300": "HGX B300", "gb200-nvl72": "GB200 NVL72",
                 "gb300-nvl72": "GB300 NVL72", "gb200-nvl4": "GB200 NVL4", "gb300-nvl4": "GB300 NVL4",
                 "rtx-pro-6000-bse": "RTX PRO 6000 Blackwell SE", "mgx-other": "Other MGX", "none": "Infrastructure"}

# (group, label, path or callable, unit)
ATTRS = [
    ("Identity", "Vendor", "vendor", ""),
    ("Identity", "Model", "model", ""),
    ("Identity", "Platform", "platform", ""),
    ("Identity", "Cooling variant", "cooling_variant", ""),
    ("Identity", "Category", "category", ""),
    ("Identity", "Form", "form", ""),
    ("Identity", "Status", "status", ""),
    ("Physical", "Rack units", "ru", "U"),
    ("Physical", "Width", ["physical.body.w_mm", "envelope_mm.w"], "mm"),
    ("Physical", "Depth", ["physical.body.d_mm", "envelope_mm.d", "depth_mm"], "mm"),
    ("Physical", "Height", ["physical.body.h_mm", "envelope_mm.h"], "mm"),
    ("Physical", "Net weight", ["physical.weight.net_kg", "weight_kg"], "kg"),
    ("Physical", "Shipping weight", "physical.weight.shipping_kg", "kg"),
    ("Physical", "Rack standard", "physical.rack.standard", ""),
    ("Physical", "Rail kit", ("physical.rack.rail_kit.name", "physical.rack.rail_kit.part_number", "physical.rack.rail_kit.type"), ""),
    ("Physical", "Min rack depth", "physical.rack.rack_depth_min_mm", "mm"),
    ("Power", "Max system power", ["electrical.max_system_w"], "W"),
    ("Power", "Typical system power", "electrical.typical_system_w", "W"),
    ("Power", "Nameplate (summary)", "power.nameplate_kw", "kW"),
    ("Power", "PSU count", ["electrical.psu.count", "power.psu.count"], ""),
    ("Power", "PSU rating", ["electrical.psu.rating_w", "power.psu.rating_w"], "W"),
    ("Power", "PSU redundancy", ["electrical.psu.redundancy", "power.psu.redundancy"], ""),
    ("Power", "PSU efficiency", "electrical.psu.efficiency", ""),
    ("Power", "Input", ["electrical.psu.input_v"], "V"),
    ("Power", "PSU inlet", "electrical.psu.inlet", ""),
    ("Power", "Cord connector", "electrical.psu.cord_connector", ""),
    ("Power", "Per-PSU draw at max", "electrical.psu.per_psu_draw_w.at_max", "W"),
    ("Power", "Busbar", ["electrical.busbar.voltage_v"], "V"),
    ("Power", "PDU / CDU capacity", ["power.rating_kw", "cooling.capacity_kw"], "kW"),
    ("Thermal", "Cooling method", ["thermal.cooling_method", "cooling.method"], ""),
    ("Thermal", "Airflow", ["thermal.airflow", "cooling.airflow"], ""),
    ("Thermal", "Airflow (max)", ["thermal.airflow_cfm.max", "cooling.cfm"], "CFM"),
    ("Thermal", "Inlet temperature", ["thermal.inlet_c", "cooling.inlet_c"], "°C"),
    ("Thermal", "ASHRAE class", "thermal.ashrae_class", ""),
    ("Thermal", "Acoustics", ["thermal.acoustics.dba", "thermal.acoustics"], "dBA"),
    ("Liquid", "Coolant", "thermal.liquid.coolant", ""),
    ("Liquid", "Flow", ["thermal.liquid.flow_lpm"], "l/min"),
    ("Liquid", "Supply temperature", "thermal.liquid.supply_c", "°C"),
    ("Liquid", "Pressure drop", ["thermal.liquid.pressure_drop_kpa"], "kPa"),
    ("Liquid", "Heat to liquid", ["thermal.liquid.heat_to_liquid_pct"], "%"),
    ("Liquid", "Liquid connectors", "thermal.liquid.connectors", ""),
    ("Compute", "GPU", ["gpus.model"], ""),
    ("Compute", "GPU count", "gpus.count", ""),
    ("Compute", "HBM per GPU", "gpus.hbm_gb", "GB"),
    ("Compute", "CPU", ["compute.cpu.model"], ""),
    ("Compute", "CPU count", "compute.cpu.count", ""),
    ("Compute", "Memory", ("compute.memory.max_gb", "compute.memory.type"), ""),
    ("Compute", "NICs", "compute.nics", ""),
    ("Compute", "DPUs", "compute.dpus", ""),
    ("Compute", "Drive bays", "compute.storage.bays", ""),
    ("I/O", "Port groups", "ports", ""),
    ("I/O", "Per-port interfaces listed", "__interfaces", ""),
    ("Management", "BMC", ("management.bmc.type", "management.bmc.firmware"), ""),
    ("Management", "Redfish", "management.bmc.redfish.supported", ""),
    ("Management", "Default credentials", "management.bmc.default_credentials", ""),
    ("3D / BIM", "CAD (STEP etc.)", "__cad", ""),
    ("3D / BIM", "BIM (Revit/IFC)", "__bim", ""),
    ("3D / BIM", "Labelled drawings", "__drawings", ""),
    ("3D / BIM", "LOD reached", "__lod", ""),
    ("Commercial", "List price", "commercial.list_price", ""),
    ("Commercial", "Warranty", "commercial.warranty", ""),
    ("Provenance", "Overall confidence", "confidence", ""),
    ("Provenance", "Sources", "__sources", ""),
]


def resolve(doc, path):
    """Return (value, conf, src) for a dotted path, honouring section-level src/conf defaults."""
    cur, conf, src = doc, None, None
    for k in path.split("."):
        if isinstance(cur, dict) and "v" in cur and k != "v":
            conf, src = cur.get("conf", conf), cur.get("src", src)
            cur = cur["v"]
        if not isinstance(cur, dict) or k not in cur:
            return None, None, None
        if "conf" in cur:
            conf = cur["conf"]
        if "src" in cur:
            src = cur["src"]
        cur = cur[k]
    if isinstance(cur, dict) and "v" in cur:
        conf, src = cur.get("conf", conf), cur.get("src", src)
        if cur.get("note") and cur["v"] is not None:
            return cur["v"], conf, src
        cur = cur["v"]
    return cur, conf, src


def fmt(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, dict):
        if set(v) <= {"min", "max", "nominal", "kind", "v", "at_flow_lpm", "basis", "note", "conf", "src", "typical"}:
            if "min" in v or "max" in v:
                s = f"{v.get('min', '')}–{v.get('max', '')}"
                if v.get("nominal") is not None:
                    s += f" (nom {v['nominal']})"
                if v.get("kind"):
                    s += f" {v['kind']}"
                return s
            if v.get("nominal") is not None:
                return str(v["nominal"])
            if v.get("typical") is not None:
                return str(v["typical"])
        if "dba" in v:
            return str(v["dba"])
        parts = [f"{k}: {fmt(x)}" for k, x in v.items() if k not in ("src", "conf") and x not in (None, [], {})]
        return "; ".join(parts) or None
    if isinstance(v, list):
        out = []
        for x in v:
            if isinstance(x, dict):
                if "group" in x and "count" in x:  # port group
                    s = f"{x['count']}× {x.get('speed_gbps', '')}G {x.get('connector', '')} {x['group']}".replace(" G ", " ")
                    out.append(s.strip())
                elif "model" in x:
                    out.append(f"{x.get('count', '')}× {x['model']}" + (f" {x.get('speed_gbps')}G" if x.get("speed_gbps") else "")
                               + (f" {x['connector']}" if x.get("connector") else ""))
                elif "form" in x:
                    out.append(f"{x.get('count', '')}× {x['form']}" + (f" ({x['face']})" if x.get("face") else ""))
                elif "type" in x:
                    out.append(" ".join(str(x[k]) for k in ("type", "size", "location") if x.get(k)))
                else:
                    out.append(fmt(x) or "")
            else:
                out.append(str(x))
        return "; ".join(o for o in out if o) or None
    return str(v)


def special(doc, key):
    geo = doc.get("geometry") or {}
    if key == "__lod":
        return lod_reached(doc), "derived", None
    if key == "__sources":
        return len(doc.get("sources") or []), None, None
    if key == "__interfaces":
        n = len(doc.get("interfaces") or [])
        return (n or None), None, None
    items = geo.get({"__cad": "cad", "__bim": "bim", "__drawings": "drawings"}[key]) or []
    if key == "__drawings":
        ok = [d for d in items if d.get("labelled")]
        if not ok:
            return (None if not items else f"{len(items)} (unlabelled)"), None, None
        return f"{len(ok)} labelled" + (", orthographic" if any(d.get("orthographic") for d in ok) else ""), None, None
    avail = [f"{i.get('format', '?')} ({i.get('access', '?')})" for i in items if i.get("access") not in (None, "none")]
    if avail:
        return "; ".join(avail), None, None
    return None, ("not_published" if items else None), None


def unwrap_nested(v):
    """Replace nested facts by their values; return (value, conf of nested facts or None)."""
    confs = []

    def rec(x):
        if isinstance(x, dict):
            if "v" in x:
                confs.append(x.get("conf"))
                return rec(x["v"])
            out = {k: rec(y) for k, y in x.items() if k not in ("src", "conf")}
            return {k: y for k, y in out.items() if y not in (None, [], {})} or None
        if isinstance(x, list):
            out = [rec(y) for y in x]
            return [y for y in out if y not in (None, [], {})] or None
        return x
    out = rec(v)
    c = next((c for c in confs if c and c != "published"), None)
    if out is None and confs and all(c == "not_published" for c in confs):
        c = "not_published"
    return out, c


def cell(doc, spec):
    """list = alternatives (first present wins); tuple = concatenate all present."""
    concat = isinstance(spec, tuple)
    paths = list(spec) if isinstance(spec, (list, tuple)) else [spec]
    if paths[0].startswith("__"):
        v, c, s = special(doc, paths[0])
        return {"v": fmt(v), "c": c, "s": s}
    vals, conf, src = [], None, None
    for p in paths:
        v, c, s = resolve(doc, p)
        if isinstance(v, (dict, list)):
            v, nc = unwrap_nested(v)
            c = nc or c
        fv = fmt(v) if v not in (None, [], {}) else None
        if fv:
            vals.append(fv)
            conf, src = conf or c, src or s
            if not concat:
                break
        elif c == "not_published":
            conf, src = conf or "not_published", src or s
    if isinstance(src, list):
        src = ", ".join(src)
    return {"v": " / ".join(dict.fromkeys(vals)) if vals else None, "c": conf if (vals or conf == "not_published") else None, "s": src}


def build():
    models, errors = [], []
    for p in sorted((ROOT / "models").rglob("*.yaml")):
        if p.name.startswith("_"):
            continue
        try:
            d = load(p)
        except Exception as e:
            errors.append(f"{p}: {e}")
            continue
        e, _ = validate(d)
        if e:
            errors.append(f"{p}: {e[:3]}")
        d["_file"] = str(p.relative_to(ROOT))
        models.append(d)
    plat = lambda d: d.get("platform") or "none"
    models.sort(key=lambda d: (PLATFORM_ORDER.index(plat(d)) if plat(d) in PLATFORM_ORDER else 99,
                               d.get("category", ""), d.get("vendor", ""), d.get("model", "")))
    rows = []
    for d in models:
        r = {"id": d["id"], "file": d["_file"], "platform": plat(d), "vendor": d.get("vendor"),
             "category": d.get("category"), "cooling": d.get("cooling_variant"), "cells": {}}
        for grp, label, spec, unit in ATTRS:
            c = cell(d, spec)
            if grp == "Identity":
                c["c"] = None
            r["cells"][label] = c
        r["sources"] = [{k: s.get(k) for k in ("key", "title", "url", "version", "date", "kind") if s.get(k)}
                        for s in d.get("sources") or []]
        rows.append(r)
    return models, rows, errors


def summary(models):
    by = defaultdict(Counter)
    for d in models:
        by[d.get("vendor")][d.get("platform") or "none"] += 1
    return {v: dict(c) for v, c in sorted(by.items())}


CSS = (Path(__file__).resolve().parent / "comparison.css").read_text() if (Path(__file__).resolve().parent / "comparison.css").exists() else ""


def write_html(rows, path, counts):
    attrs = [{"g": g, "l": l, "u": u} for g, l, _, u in ATTRS]
    data = json.dumps({"rows": rows, "attrs": attrs, "platforms": PLATFORM_NAME}, separators=(",", ":"), default=str)
    tpl = (Path(__file__).resolve().parent / "comparison_template.html").read_text()
    n_srv = sum(1 for r in rows if r["category"] and r["category"].startswith("it.gpu_server") or (r["category"] or "").startswith("it.rack.nvl"))
    page = (tpl.replace("/*DATA*/", data.replace("</", "<\\/"))
            .replace("{{N_MODELS}}", str(len(rows)))
            .replace("{{N_SERVERS}}", str(n_srv))
            .replace("{{N_VENDORS}}", str(len({r['vendor'] for r in rows})))
            .replace("{{DATE}}", datetime.date.today().isoformat()))
    bluf = ROOT / "research" / "equipment-comparison_bluf.html"
    if bluf.exists():
        page = page.replace("<!--BLUF-->", bluf.read_text())
    poc = ROOT / "research" / "equipment-comparison_poc.html"
    if poc.exists():
        import base64
        html_poc = poc.read_text()
        for img in sorted(paths.out_dir("poc").rglob("*.png")):
            key = "{{IMG:" + img.name + "}}"
            if key in html_poc:
                html_poc = html_poc.replace(key, "data:image/png;base64," + base64.b64encode(img.read_bytes()).decode())
        page = page.replace("<!--POC-->", html_poc)
    Path(path).write_text(page)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", default=str(paths.data("reports", "2026-12-07-server-options-comparison.html")))
    ap.add_argument("--yaml", default=str(ROOT / "research" / "equipment-comparison.yaml"))
    a = ap.parse_args()
    models, rows, errors = build()
    counts = summary(models)
    out = {"generated": datetime.date.today().isoformat(), "generator": "tools/build_comparison.py",
           "schema": "sd-dc/equipment@0.2", "models": len(rows), "count_by_vendor_platform": counts,
           "attributes": [{"group": g, "label": l, "unit": u} for g, l, _, u in ATTRS],
           "rows": [{"id": r["id"], "file": r["file"], "platform": r["platform"], "vendor": r["vendor"],
                     "category": r["category"], "cooling": r["cooling"],
                     "values": {k: ({"v": c["v"], "conf": c["c"], "src": c["s"]} if c["c"] or c["s"] else c["v"])
                                for k, c in r["cells"].items() if c["v"] is not None or c["c"]}} for r in rows]}
    Path(a.yaml).parent.mkdir(parents=True, exist_ok=True)
    Path(a.yaml).write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=140))
    write_html(rows, a.html, counts)
    print(f"{len(rows)} models; {len(errors)} files with errors")
    for e in errors:
        print("  ", e)
