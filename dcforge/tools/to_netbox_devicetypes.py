#!/usr/bin/env python3
"""Write NetBox device-type YAML (netbox-community/devicetype-library schema) for catalogue items.

    python3 tools/to_netbox_devicetypes.py out/netbox/device-types [--public-only] [ids...]

Fills the library's required fields (manufacturer, model, slug, u_height, is_full_depth) and weight, airflow,
cooling_method (schema field added 2026-12-01), interfaces (names as the device OS reports them, per
cluster-ops/INTERFACE.md section 2), power-ports (one per PSU inlet), and leaves console-ports and front/rear
ports to the item where the catalogue does not hold them yet. 0U and passive items are skipped except patch
panels, which become front/rear-port stubs.
"""
import pathlib
import re
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from refarch import load_equipment  # noqa: E402

IFTYPE = {  # (connector or speed) -> NetBox interface type
    ("OSFP", 800): "800gbase-x-osfp", ("OSFP", 1600): "1.6tbase-x-osfp1600", ("OSFP", 400): "400gbase-x-osfp",
    ("QSFP112", 400): "400gbase-x-qsfp112", ("QSFP-DD", 400): "400gbase-x-qsfpdd", ("QSFP28", 100): "100gbase-x-qsfp28",
    ("SFP28", 25): "25gbase-x-sfp28", ("RJ45", 1): "1000base-t", ("RJ45", 10): "10gbase-t",
}
AIRFLOW = {"front-to-rear": "front-to-rear", "C2P": "front-to-rear", "P2C": "rear-to-front"}


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def iftype(p, ib=False):
    conn = (str(p.get("connector") or "").split() or [""])[0]
    t = IFTYPE.get((conn, int(p.get("speed_gbps") or 0)), "other")
    if ib and p.get("speed_gbps") in (800, 1600):
        return "infiniband-xdr"
    return t


def devicetype(e):
    cat = e["category"]
    ib = "infiniband" in cat
    d = {"manufacturer": e["vendor"].split(" (")[0], "model": e["model"], "slug": slug(f"{e['vendor'].split(' (')[0]}-{e['model']}"),
         "part_number": (e.get("part_numbers") or [None])[0], "u_height": e["ru"],
         "is_full_depth": bool((e.get("depth_mm") or 700) > 600), "weight": e.get("weight_kg"), "weight_unit": "kg",
         "airflow": AIRFLOW.get((e.get("cooling") or {}).get("airflow")),
         "cooling_method": {"air": "air", "dlc": "hybrid", "liquid": "liquid"}.get((e.get("cooling") or {}).get("method")),
         "comments": f"sd-dc catalogue `{e['id']}`, confidence {e.get('confidence')}. "
                     + "; ".join(f"{s.get('title', s['key'])} {s.get('url', '')}" for s in e.get("sources", []) if s.get("public")),
         "interfaces": [], "power-ports": []}
    for p in e.get("ports", []):
        if p.get("kind") in ("electrical", "pipe"):
            continue
        g, n = p["group"], p["count"]
        if cat.startswith("it.gpu_server") or cat.startswith("it.server") or cat.startswith("it.storage"):
            if p.get("fabric_role") == "oob":
                d["interfaces"].append({"name": "bmc", "type": "1000base-t", "mgmt_only": True})
            elif p.get("fabric_role") == "compute":
                d["interfaces"] += [{"name": f"ib{i}", "label": f"CX8-{i + 1}", "type": iftype(p, ib=True)} for i in range(n)]
            elif p.get("fabric_role") == "converged":
                d["interfaces"] += [{"name": f"bf{i // 2}p{i % 2}", "label": f"BF3-{i // 2 + 1} P{i % 2 + 1}", "type": iftype(p)}
                                    for i in range(n)]
            else:
                d["interfaces"] += [{"name": f"{g}{i}", "type": iftype(p)} for i in range(n)]
        elif cat.startswith("it.network"):
            base = "p" if ib else "swp"
            d["interfaces"] += [{"name": f"{base}{i + 1}", "type": iftype(p, ib)} for i in range(n)]
    if cat.startswith("it.network"):
        d["interfaces"].append({"name": "eth0", "type": "1000base-t", "mgmt_only": True})
    psu = (e.get("power") or {}).get("psu") or {}
    cords = psu.get("cords") or psu.get("count") or (2 if (e.get("power") or {}).get("nameplate_kw") else 0)
    per = max(1, cords // max(1, psu.get("count") or cords))
    draw = round(1000 * (e.get("power") or {}).get("nameplate_kw", 0) / max(1, cords))
    for i in range(cords):
        nm = f"PSU{i // per + 1}" + (f"-{'AB'[i % per]}" if per > 1 else "")
        d["power-ports"].append({"name": nm, "type": "iec-60320-c20", "maximum_draw": draw})
    if cat == "it.passive.patch_panel":
        d.pop("power-ports")
        d.pop("interfaces")
        d["rear-ports"] = [{"name": "MPO1", "type": "mpo", "positions": 12}]
    return {k: v for k, v in d.items() if v not in (None, [], "")}


def main():
    out = pathlib.Path(sys.argv[1])
    public_only = "--public-only" in sys.argv
    ids = [a for a in sys.argv[2:] if not a.startswith("--")]
    eq = load_equipment()
    n = 0
    for k, e in eq.items():
        if ids and k not in ids:
            continue
        if public_only and not e.get("public"):
            continue
        if e["ru"] == 0 or e["category"] in ("it.passive.blank", "it.passive.cable_manager"):
            continue
        dt = devicetype(e)
        p = out / dt["manufacturer"] / f"{dt['slug']}.yaml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("---\n" + yaml.safe_dump(dt, sort_keys=False, width=120, allow_unicode=True))
        n += 1
    print(f"{n} device types -> {out}")


if __name__ == "__main__":
    main()
