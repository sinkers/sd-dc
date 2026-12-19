#!/usr/bin/env python3
"""Lean ref-arch catalogue copy (sd-dc/ref-arch/equipment@0.1 fields only) from a model file.

    python3 tools/to_catalogue.py models/<vendor>/<model>.yaml [...] --out ../catalogue/equipment [--check]
--check prints where 0.1 summary fields disagree with the 0.2 detail (detail wins, SCHEMA.md section 0).
"""
import argparse
from pathlib import Path

import yaml

from schema import load, g, val

KEEP = ["id", "category", "vendor", "model", "part_numbers", "aliases", "description", "ru", "mount", "depth_mm",
        "envelope_mm", "weight_kg", "power", "cooling", "gpus", "capacity", "ports", "roles", "confidence", "public", "sources"]


def check(d):
    out = []
    pairs = [("weight_kg", "physical.weight.net_kg"), ("depth_mm", "physical.body.d_mm"),
             ("power.psu.count", "electrical.psu.count"), ("power.psu.rating_w", "electrical.psu.rating_w"),
             ("cooling.airflow", "thermal.airflow")]
    for a, b in pairs:
        va, vb = g(d, a), g(d, b)
        if va is not None and vb is not None and str(va) != str(vb):
            out.append(f"{a}={va} vs {b}={vb}")
    mx = g(d, "electrical.max_system_w")
    if mx and g(d, "power.nameplate_kw") and abs(float(mx) / 1000 - float(g(d, "power.nameplate_kw"))) > 0.05:
        out.append(f"power.nameplate_kw={g(d, 'power.nameplate_kw')} vs electrical.max_system_w={mx}")
    return out


def lean(d):
    def unwrap(x):
        if isinstance(x, dict):
            if "v" in x:
                return unwrap(x["v"])
            return {k: unwrap(v) for k, v in x.items() if k not in ("src", "conf")}
        if isinstance(x, list):
            return [unwrap(v) for v in x]
        return x
    return {k: unwrap(d[k]) for k in KEEP if k in d}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    for f in a.files:
        d = load(f)
        if a.check:
            for m in check(d):
                print(f"{d['id']}: {m}")
        if a.out:
            o = Path(a.out) / f"{d['id']}.yaml"
            o.write_text(yaml.safe_dump(lean(d), sort_keys=False, allow_unicode=True))
