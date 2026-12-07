#!/usr/bin/env python3
"""NetBox devicetype-library YAML from model files (SCHEMA.md section 11).

    python3 tools/to_netbox.py models/<vendor>/<model>.yaml [...] --out netbox/device-types
"""
import argparse
from pathlib import Path

import yaml

from schema import load, val, g

AIRFLOW = {"front-to-rear", "rear-to-front", "left-to-right", "right-to-left", "side-to-rear", "passive", "mixed"}


def convert(d):
    nb = {"manufacturer": d["vendor"], "model": d["model"], "slug": d["id"]}
    if d.get("part_numbers"):
        nb["part_number"] = str(val(d["part_numbers"][0]))
    nb["u_height"] = g(d, "ru") or 0
    depth = g(d, "physical.body.d_mm") or g(d, "envelope_mm.d") or g(d, "depth_mm")
    nb["is_full_depth"] = bool(depth and isinstance(depth, (int, float)) and float(depth) > 600)
    af = g(d, "thermal.airflow") or g(d, "cooling.airflow")
    if af in AIRFLOW:
        nb["airflow"] = af
    w = g(d, "physical.weight.net_kg") or val(d.get("weight_kg"))
    if w:
        nb["weight"], nb["weight_unit"] = float(w), "kg"
    nb["comments"] = (d.get("description") or "").strip()[:900] + "\n\nSources: " + ", ".join(
        dict.fromkeys(s.get("url", s["key"]) for s in d.get("sources") or [] if s.get("public", True)))
    if d.get("interfaces"):
        nb["interfaces"] = [{k: v for k, v in {"name": i["name"], "label": i.get("label"), "type": i.get("type"),
                                               "mgmt_only": i.get("mgmt_only") or i.get("class") in ("bmc", "oob") or None}.items() if v is not None}
                            for i in d["interfaces"]]
    if d.get("power_ports"):
        nb["power-ports"] = [{k: v for k, v in {"name": p["name"], "label": p.get("label"), "type": p.get("type"),
                                                "maximum_draw": val(p.get("maximum_draw_w")),
                                                "allocated_draw": val(p.get("allocated_draw_w"))}.items() if v is not None}
                             for p in d["power_ports"]]
    if d.get("console_ports"):
        nb["console-ports"] = [{k: v for k, v in {"name": p["name"], "label": p.get("label"), "type": p.get("type")}.items() if v}
                               for p in d["console_ports"]]
    if d.get("power_outlets"):
        nb["power-outlets"] = [{k: v for k, v in {"name": str(p["name"]), "type": p.get("type"), "power_port": p.get("power_port"),
                                                  "feed_leg": p.get("feed_leg")}.items() if v} for p in d["power_outlets"]]
    for a, b in (("front_ports", "front-ports"), ("rear_ports", "rear-ports"), ("module_bays", "module-bays")):
        if d.get(a):
            nb[b] = d[a]
    return nb


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", default="netbox/device-types")
    a = ap.parse_args()
    for f in a.files:
        d = load(f)
        nb = convert(d)
        o = Path(a.out) / d["vendor"].replace(" ", "_") / f"{d['id']}.yaml"
        o.parent.mkdir(parents=True, exist_ok=True)
        o.write_text("---\n" + yaml.safe_dump(nb, sort_keys=False, allow_unicode=True))
        print(o)
