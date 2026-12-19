#!/usr/bin/env python3
"""Apply data/supermicro-manual-facts.yaml (facts read from Supermicro user manuals) to equipment/models/supermicro/.

    tools/apply_smc_manuals.py [--dry-run]

Writes only non-face facts (stream C owns `faces`): electrical.psu (count, rating, per-input ratings, redundancy, model,
inlet), electrical.max_system_w (or not_published with the manual as a place looked), physical.manual_dimensions
(and physical.body where the model has none), thermal.fans, thermal.environment, management.bmc, manual_ports,
thermal.liquid.manual_connections, and a `sources` entry per manual. Every fact cites manual, revision and page.
Models covered by a manual but missing from the catalogue are created (LOD 100). Re-runnable: re-reads each file
just before writing it.
"""
import argparse
import pathlib
import re

import yaml
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIR = paths.cat("models", "supermicro")
ACCESSED = "2026-12-07"

# manual -> equipment id (None = manual does not match the indexed product; skipped)
MAP = {"MNL-2919": "supermicro-as-4126gs-nb3rt-lcc", "MNL-2917": "supermicro-sys-422gs-nb3rt-lcc",
       "MNL-2871": "supermicro-sys-422gs-nb3rt-alc", "MNL-2801": "supermicro-as-4126gs-nbr-lcc",
       "MNL-2814": "supermicro-sys-421ge-nbrt-lcc", "MNL-2673": "supermicro-sys-421ge-tnhr2-lcc",
       "MNL-2867": "supermicro-sys-822gs-nb3rt", "MNL-2878": "supermicro-sys-822gs-nbrt",
       "MNL-2865": "supermicro-as-8126gs-nb3rt", "MNL-2800": "supermicro-as-a126gs-tnbr",
       "MNL-2804": "supermicro-sys-422gl-nr", "MNL-2767": "supermicro-as-5126gs-tnrt",
       "MNL-2769": "supermicro-sys-522ga-nrt", "MNL-2846": "supermicro-ars-121gl-nbo",
       "MNL-2880": "supermicro-ars-121gl-nb2b-lcc", "MNL-2704": "supermicro-as-4125gs-tnhr2-lcc",
       "MNL-2695": "supermicro-sys-221ge-tnht-lcc", "MNL-2824": "supermicro-sys-221ge-tnht-lc1",
       "MNL-2508": None, "MNL-2762": None, "MNL-2718": None}
NEW = {  # models the manuals cover that the catalogue lacked: identity fields only, facts come from the manual
    "supermicro-sys-421ge-nbrt-lcc": dict(model="SYS-421GE-NBRT-LCC", platform="hgx-b200", cooling_variant="dlc", ru=4,
                                          form="4U chassis", category="it.gpu_server"),
    "supermicro-ars-121gl-nb2b-lcc": dict(model="ARS-121GL-NB2B-LCC", platform="gb200-nvl4", cooling_variant="dlc", ru=1,
                                          form="1U busbar-fed tray (GB200 NVL4: 2 Grace + 4 B200)", category="it.gpu_server"),
    "supermicro-as-4125gs-tnhr2-lcc": dict(model="AS-4125GS-TNHR2-LCC", platform="hgx-h100", cooling_variant="dlc", ru=4,
                                           form="4U chassis", category="it.gpu_server"),
    "supermicro-sys-221ge-tnht-lcc": dict(model="SYS-221GE-TNHT-LCC", platform="hgx-h100", cooling_variant="dlc", ru=2,
                                          form="2U chassis (HGX H100 4-GPU)", category="it.gpu_server"),
    "supermicro-sys-221ge-tnht-lc1": dict(model="SYS-221GE-TNHT-LC1", platform="hgx-h100", cooling_variant="dlc", ru=2,
                                          form="2U chassis (HGX H100 4-GPU)", category="it.gpu_server"),
}


def fact(v, key, page, note=None, conf="published"):
    n = f"p.{page}" if page else ""
    if note:
        n = f"{n}; {note}" if n else note
    return {"v": v, "conf": conf, "src": [key], **({"note": n} if n else {})}


def num(x):
    if isinstance(x, (int, float)):
        return x
    m = re.match(r"^\s*([\d.]+)", str(x or ""))
    return float(m.group(1)) if m else None


def apply(rec, d, key):
    f = rec.get("facts") or {}
    psu = f.get("psu") or {}
    pg = psu.get("page")
    el = d.setdefault("electrical", {})
    ep = el.setdefault("psu", {}) if isinstance(el.get("psu"), dict) or el.get("psu") is None else el["psu"]
    if not isinstance(ep, dict):
        ep = el["psu"] = {}
    if psu.get("count"):
        ep["count"] = fact(psu["count"], key, pg, psu.get("quote"))
    if psu.get("rating_w"):
        ep["rating_w"] = fact(psu["rating_w"], key, pg)
    if psu.get("redundancy"):
        ep["redundancy"] = fact(psu["redundancy"], key, pg)
    if psu.get("rating_by_input"):
        ep["rating_by_input"] = fact([{"input": f"{r.get('vac')} Vac", "w": r.get("w")} if isinstance(r, dict)
                                      else {"text": str(r)} for r in psu["rating_by_input"]], key, pg)
    if psu.get("model"):
        ep["model"] = fact(psu["model"], key, pg)
    if psu.get("efficiency"):
        ep["efficiency"] = fact(psu["efficiency"], key, pg)
    if psu.get("inlet"):
        ep["inlet_manual"] = fact(psu["inlet"], key, pg)
        if "two c20" in str(psu["inlet"]).lower():
            ep["inlet"] = fact("iec-60320-c20", key, pg, "two C20 inlets per PSU")
            ep["inlets_per_psu"] = fact(2, key, pg, "both inlets must be energised for main output")
            ep["cord_connector"] = fact("C19", key, pg)
    else:
        ep.setdefault("inlet_manual", fact(None, key, pg, "inlet connector type not stated in the manual", "not_published"))
    pw = d.setdefault("power", {})
    if isinstance(pw, dict):
        sp = pw.setdefault("psu", {}) or {}
        for k in ("count", "rating_w", "redundancy"):
            if psu.get(k):
                sp[k] = psu[k]
        pw["psu"] = sp
    mx = f.get("max_system_w") or {}
    if mx.get("v"):
        el["max_system_w"] = fact(num(mx["v"]), key, mx.get("page"), mx.get("quote"))
    elif not isinstance(el.get("max_system_w"), (int, float)) and not (
            isinstance(el.get("max_system_w"), dict) and el["max_system_w"].get("v")):
        old = el.get("max_system_w") if isinstance(el.get("max_system_w"), dict) else {}
        src = sorted(set((old.get("src") or []) + [key]))
        el["max_system_w"] = {"v": None, "conf": "not_published", "src": src,
                              "note": "no maximum system power in the user manual" + (f"; {old['note']}" if old.get("note") else "")}
    dim = f.get("dimensions") or {}
    if dim.get("w_mm") or dim.get("d_mm"):
        ph = d.setdefault("physical", {})
        ph["manual_dimensions"] = fact({k: dim.get(k) for k in ("w_mm", "h_mm", "d_mm")}, key, dim.get("page"),
                                       dim.get("quote") or dim.get("chassis"))
        body = ph.get("body") or {}
        if not any(num(body.get(k)) for k in ("w_mm", "d_mm")):
            ph["body"] = {k: dim.get(k) for k in ("w_mm", "h_mm", "d_mm")}
            d["envelope_mm"] = {"w": dim.get("w_mm"), "d": dim.get("d_mm"), "h": dim.get("h_mm")}
            d["depth_mm"] = dim.get("d_mm")
    wt = f.get("weight") or {}
    if wt.get("net_kg"):
        d.setdefault("physical", {}).setdefault("weight", {})["net_kg"] = fact(wt["net_kg"], key, wt.get("page"))
        d["weight_kg"] = wt["net_kg"]
    th = d.setdefault("thermal", {})
    af = f.get("airflow") or {}
    if af.get("fan_count"):
        th["fans_manual"] = fact({"count": af["fan_count"], "text": af.get("fans")}, key, af.get("page"))
    if af.get("direction"):
        th["airflow_manual"] = fact(af["direction"], key, af.get("page"))
    env = f.get("environment") or {}
    if env.get("operating_temp"):
        th["environment_manual"] = fact({k: v for k, v in env.items() if k != "page"}, key, env.get("page"))
    lq = f.get("liquid") or {}
    if any(lq.get(k) for k in ("connectors", "coolant", "flow_lpm", "leak_detection")):
        th.setdefault("liquid", {})
        if isinstance(th["liquid"], dict):
            th["liquid"]["manual_connections"] = fact({k: lq.get(k) for k in ("connectors", "coolant", "flow_lpm", "inlet_temp",
                                                                              "pressure", "leak_detection") if lq.get(k)},
                                                      key, lq.get("page"), lq.get("quote"))
    bmc = f.get("bmc") or {}
    if bmc.get("count"):
        d.setdefault("management", {})
        if isinstance(d["management"], dict):
            d["management"]["bmc_port_manual"] = fact({k: bmc.get(k) for k in ("count", "speed", "connector", "location")},
                                                      key, bmc.get("page"), bmc.get("quote"))
    if f.get("ports"):
        d["manual_ports"] = fact([{k: v for k, v in p.items() if k not in ("also_pages",)} for p in f["ports"]], key,
                                 None, "network and expansion ports as listed in the manual (page per entry)")
    if f.get("gpus"):
        d["gpus_manual"] = fact({k: v for k, v in f["gpus"].items() if k != "page"}, key, f["gpus"].get("page"))
    if rec.get("notes"):
        d["manual_notes"] = {"src": [key], "notes": rec["notes"]}
    srcs = d.setdefault("sources", []) or []
    srcs = [s for s in srcs if not (isinstance(s, dict) and s.get("key") == key)]
    srcs.append({"key": key, "kind": "user_guide", "title": f"Supermicro {rec['product']} User's Manual {rec['manual']}",
                 "url": rec.get("url"), "version": f"Revision {rec.get('rev')}", "accessed": ACCESSED, "public": True,
                 "local": f"vendor-docs/supermicro/{rec['manual']}.pdf"})
    d["sources"] = srcs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    recs = yaml.safe_load(paths.cat("research", "supermicro-manual-facts.yaml").read_text())
    for rec in recs:
        eid = MAP.get(rec["manual"])
        if not eid:
            print(f"skip {rec['manual']} ({rec['product']}): manual does not match the indexed product or is non-NVIDIA")
            continue
        p = DIR / (eid.replace("supermicro-", "") + ".yaml")
        existed = p.exists()
        if existed:
            d = yaml.safe_load(p.read_text())
        else:
            n = NEW[eid]
            d = {"schema": "sd-dc/equipment@0.2", "id": eid, "category": n["category"], "vendor": "Supermicro",
                 "model": n["model"], "part_numbers": [n["model"]], "aliases": [], "platform": n["platform"],
                 "cooling_variant": n["cooling_variant"], "form": n["form"], "status": "shipping",
                 "description": f"{n['model']}: facts from the Supermicro user manual only (LOD 100).", "lod": 100,
                 "public": True, "confidence": "published", "ru": n["ru"], "mount": "rack",
                 "power": {"nameplate_kw": None, "basis": "PSU-derived in the generator (usable PSU capacity at redundancy)"},
                 "cooling": {"method": n["cooling_variant"], "liquid_fraction": None}, "ports": [], "sources": []}
            g = (rec.get("facts") or {}).get("gpus") or {}
            d["gpus"] = {"model": g.get("model"), "count": g.get("count")}
        key = rec["manual"].lower()
        apply(rec, d, key)
        if not a.dry_run:
            p.write_text(yaml.safe_dump(d, sort_keys=False, width=120, allow_unicode=True))
        print(f"{'' if existed else 'NEW '}{eid:40} <- {rec['manual']} rev {rec.get('rev')}")


if __name__ == "__main__":
    main()
