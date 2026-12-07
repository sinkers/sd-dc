#!/usr/bin/env python3
"""Fill the 0.1 summary fields the ref-arch generator reads from the 0.2 detail (SCHEMA.md section 0).

    python3 tools/sync_summary.py [--dry-run] [files...]   (default: every models/**/*.yaml)

Only fills fields that are missing; never overwrites a value already present. Filled:
  weight_kg              <- physical.weight.net_kg
  depth_mm, envelope_mm  <- physical.body
  power.nameplate_kw     <- electrical.max_system_w / 1000
  cooling.method         <- thermal.cooling_method / cooling_variant
  cooling.airflow        <- thermal.airflow
  cooling.liquid_fraction<- thermal.liquid.heat_to_liquid_pct / 100; or 0 for air-cooled items (all heat to air)
  cooling.heat_to_air_fraction = 1 - liquid_fraction when the fraction is known
Files are rewritten with PyYAML (key order kept; comments are lost), so only files that change are written.
"""
import argparse
from pathlib import Path

import yaml

from schema import g, load, val

import _data  # noqa: E402
ROOT = _data.cat()


def sync(d):
    changed = []
    if d.get("weight_kg") is None and g(d, "physical.weight.net_kg") is not None:
        d["weight_kg"] = float(g(d, "physical.weight.net_kg"))
        changed.append("weight_kg")
    body = g(d, "physical.body") or {}
    if d.get("depth_mm") is None and g(d, "physical.body.d_mm") is not None:
        d["depth_mm"] = float(g(d, "physical.body.d_mm"))
        changed.append("depth_mm")
    if not d.get("envelope_mm") and all(g(d, f"physical.body.{k}_mm") is not None for k in "wdh"):
        d["envelope_mm"] = {k: float(g(d, f"physical.body.{k}_mm")) for k in "wdh"}
        changed.append("envelope_mm")
    mx = g(d, "electrical.max_system_w")
    pw = d.setdefault("power", {}) if (mx is not None) else d.get("power")
    if mx is not None and pw.get("nameplate_kw") is None:
        pw["nameplate_kw"] = round(float(mx) / 1000, 3)
        pw.setdefault("basis", "electrical.max_system_w (vendor maximum system power)")
        changed.append("power.nameplate_kw")
    cat = d.get("category", "")
    if cat.startswith(("it.", "cooling.cdu")) and not cat.startswith(("it.passive", "it.network.nic", "it.network.dpu", "it.gpu.")):
        c = d.setdefault("cooling", {})
        method = g(d, "thermal.cooling_method") or {"air": "air", "dlc": "dlc", "hybrid": "dlc"}.get(d.get("cooling_variant"))
        if c.get("method") is None and method:
            c["method"] = method
            changed.append("cooling.method")
        if c.get("airflow") is None and g(d, "thermal.airflow"):
            c["airflow"] = g(d, "thermal.airflow")
            changed.append("cooling.airflow")
        if val(c.get("liquid_fraction")) is None:
            pct = g(d, "thermal.liquid.heat_to_liquid_pct")
            if pct is not None:
                c["liquid_fraction"] = round(float(pct) / 100, 3)
                c["liquid_fraction_basis"] = "thermal.liquid.heat_to_liquid_pct (see its source)"
                changed.append("cooling.liquid_fraction")
            elif d.get("cooling_variant") == "air" and cat.startswith(("it.gpu_server", "it.server", "it.storage", "it.network.switch")):
                c["liquid_fraction"] = 0.0
                c["liquid_fraction_basis"] = "air-cooled: all heat to air (derived from cooling_variant)"
                changed.append("cooling.liquid_fraction")
            elif d.get("cooling_variant") in ("dlc", "hybrid"):
                c.setdefault("liquid_fraction_basis", "not published by the vendor; the layout uses the architecture/facility default")
        if val(c.get("liquid_fraction")) is not None and c.get("heat_to_air_fraction") is None:
            c["heat_to_air_fraction"] = round(1 - float(val(c["liquid_fraction"])), 3)
            changed.append("cooling.heat_to_air_fraction")
    return changed


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    files = [Path(f) for f in a.files] or [p for p in sorted((ROOT / "models").rglob("*.yaml")) if not p.name.startswith("_")]
    for p in files:
        d = load(p)
        ch = sync(d)
        if ch:
            print(f"{p.relative_to(ROOT) if p.is_absolute() else p}: {', '.join(ch)}")
            if not a.dry_run:
                p.write_text(yaml.safe_dump(d, sort_keys=False, width=140, allow_unicode=True))
