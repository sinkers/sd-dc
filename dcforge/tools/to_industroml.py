#!/usr/bin/env python3
"""Export a generated layout (sd-dc/rack-layout@0.2) as an IndustroML 0.2 model.

    tools/to_industroml.py out/<example>/layout.json [-o out/<example>/industroml.json] [--industroml-check]

Mapping (DESIGN.md section 4): hall -> container `room`, row -> `area`, rack -> `rack`; every powered or connected
device -> `asset` in its rack (hall devices in their row); every cable end -> an `interface` ASSET.PORT; every cable
-> a `connection` (data -> data_link, power -> cable, pipe -> pipe, NVLink -> data_link). Assets carry the ontology
labels (refarch/onto.py), so the model references ../../ontology/gpu-cluster.yaml and IndustroML's
`ontology.py check` runs on it unchanged. Passive slots (blanks, patch panels without cables) are not exported.

IndustroML's closed enums have no GPU server, InfiniBand switch, power shelf, coolant or NVLink values yet (DESIGN.md
section 4 proposal); the nearest enum is used and the exact term is kept in attributes (kind_detail, medium_detail).
--industroml-check runs $INDUSTROML_DIR/ontology.py check on the result (read-only use of an IndustroML checkout).
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from refarch.onto import labels  # noqa: E402

ROOT = HERE.parent
INDUSTROML = pathlib.Path(os.environ.get("INDUSTROML_DIR") or paths.CODE_ROOT.parent.parent / "industroml")


def asset_kind(d, e):
    cat = e.get("category") or ""
    if d.get("system"):
        return "server", "nvl72_rack_system"
    if cat.startswith("it.gpu"):
        return "server", "gpu_server"
    if cat.startswith("it.network.switch.infiniband"):
        return "ethernet_switch", "infiniband_switch"
    if cat.startswith("it.network.switch.nvlink"):
        return "ethernet_switch", "nvlink_switch_tray"
    if cat.startswith("it.network.switch"):
        return "ethernet_switch", None
    if cat.startswith("it.network.firewall") or "fortigate" in d["equipment"]:
        return "firewall", None
    if cat.startswith("it.network"):
        return "router", None
    if cat.startswith("it.storage"):
        return "nas", "storage_node"
    if cat.startswith("it.server"):
        return "server", None
    if cat.startswith("power.rack_pdu"):
        return "pdu", None
    if cat.startswith("power.power_shelf"):
        return "pdu", "power_shelf"
    if cat.startswith(("power.busbar", "power.busway")):
        return "busbar_section", cat.split(".")[-1]
    if cat.startswith("cooling.cdu"):
        return "cdu", None
    if cat.startswith("cooling.manifold"):
        return "header", "rack_coolant_manifold"
    if cat.startswith("it.passive"):
        return "load", "passive"
    return "load", cat or None


def medium(c):
    if c["kind"] == "pipe":
        return "mechanical", "pipe_flanged", "coolant hose with quick disconnects"
    if c["kind"] == "power":
        if c["fabric"] == "busbar":
            return "electrical", "dc_lv", "50 V DC rack busbar"
        if c["fabric"] == "feed":
            return "electrical", "ac_lv_3ph", None
        return "electrical", "ac_lv_1ph", c.get("medium")
    if c["kind"] == "nvlink":
        return "data", "ethernet_fiber", "NVLink copper (cable cartridge)"
    if c["fabric"] == "oob" or (c.get("medium") or "").startswith("cat"):
        return "data", "ethernet_rj45", None
    return "data", "ethernet_fiber", c.get("medium") or "optical or DAC (not chosen)"


def safe(s):
    return re.sub(r"[^A-Za-z0-9]+", "-", str(s)).strip("-") or "x"


def export(layout, onto_ref):
    eq = layout["equipment"]
    lab = labels(layout)
    used = {c[e] for c in layout["cables"] for e in ("a", "b")}
    hall_id = "HALL"
    containers = [{"id": hall_id, "name": f"Hall: {layout['architecture'].get('title', '')}", "type": "room",
                   "attributes": {"extent_mm": (layout.get("hall") or {}).get("extent_mm"),
                                  "containment": (layout.get("hall") or {}).get("containment")}}]
    for row in (layout.get("hall") or {}).get("rows", []):
        containers.append({"id": f"ROW-{row['id']}", "name": f"Row {row['id']}", "type": "area", "parent": hall_id,
                           "attributes": {"front": row["front"]}})
    for r in layout["racks"]:
        p = r.get("position") or {}
        containers.append({"id": r["id"], "name": f"Rack {r['id']} ({r.get('type')})", "type": "rack",
                           "parent": f"ROW-{p['row']}" if p.get("row") else hall_id,
                           "attributes": {"rack_type": r.get("type"), "template": r.get("template"), "rack_u": r["rack_u"],
                                          "position": p, "totals": {k: v for k, v in r["totals"].items()
                                                                    if k.endswith("_kw") or k == "weight_kg"}}})
    assets = []
    rackpos = {r["id"]: r.get("position") or {} for r in layout["racks"]}
    for d in layout["devices"]:
        e = eq.get(d["equipment"]) or {}
        cat = e.get("category") or ""
        if cat.startswith("it.passive") and d["id"] not in used:
            continue
        kind, detail = asset_kind(d, e)
        dom = "electrical" if cat.startswith("power") else "mechanical" if cat.startswith("cooling") else "data"
        cont = d.get("rack") or (f"ROW-{d['row']}" if d.get("row") else hall_id)
        attrs = {"manufacturer": e.get("vendor"), "model": e.get("model"), "catalogue_id": d["equipment"],
                 "role": d["role"], "u": d.get("u"), "ru": d.get("ru"), "power": d.get("power")}
        if detail:
            attrs["kind_detail"] = detail
        if d.get("parent"):
            attrs["parent_system"] = d["parent"]
        a = {"id": d["id"], "name": f"{d['role']} {d['id']}", "domain": dom, "kind": kind, "container": cont,
             "labels": sorted(lab[d["id"]] | {d["role"]}), "attributes": {k: v for k, v in attrs.items() if v is not None}}
        p = rackpos.get(d.get("rack")) or {}
        if p:
            a["schematic"] = {"at": [round((p["x_mm"] + p["w_mm"] / 2) / 1000, 3), round((p["y_mm"] + p["d_mm"] / 2) / 1000, 3)]}
        assets.append(a)
    aid = {a["id"] for a in assets}
    ifaces, conns, seen = [], [], set()
    for c in layout["cables"]:
        dom, med, detail = medium(c)
        ends = []
        for end in ("a", "b"):
            if c[end] not in aid:
                break
            iid = f"{c[end]}.{safe(c[end + '_port'])}"
            if iid not in seen:
                seen.add(iid)
                role = None
                if c["kind"] == "pipe":
                    role = c.get("flow") if c.get("flow") in ("supply", "return") else None
                elif c["kind"] == "power":
                    role = "in" if end == "a" else "out"
                i = {"id": iid, "asset": c[end], "name": c[end + "_port"], "domain": dom, "medium": med}
                if role:
                    i["role"] = role
                if detail:
                    i["attributes"] = {"medium_detail": detail}
                ifaces.append(i)
            ends.append(iid)
        if len(ends) != 2:
            continue
        typ = {"data": "data_link", "nvlink": "data_link", "power": "cable", "pipe": "pipe"}[c["kind"]]
        attrs = {k: c.get(k) for k in ("fabric", "speed_gbps", "length_m", "medium", "rail", "plane", "links", "side", "flow")
                 if c.get(k) is not None}
        conns.append({"id": c["id"], "type": typ, "from": ends[0], "to": ends[1], "attributes": attrs})
    return {
        "meta": {"format": "IndustroML", "version": "0.2",
                 "site_name": f"{layout['architecture'].get('title')} ({layout['sizing']['nodes']} nodes)",
                 "units": {"length": "m", "power": "kW"},
                 "source": {"schema": layout["schema"], "architecture": layout["architecture"].get("id"),
                            "generator": "sd-dc ref-arch tools/to_industroml.py"}},
        "ontology": onto_ref,
        "containers": containers, "assets": assets, "interfaces": ifaces, "connections": conns,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    paths.add_args(ap)
    ap.add_argument("layout")
    ap.add_argument("-o", "--out")
    ap.add_argument("--industroml-check", action="store_true")
    a = paths.apply_args(ap.parse_args())
    lp = pathlib.Path(a.layout)
    out = pathlib.Path(a.out) if a.out else lp.with_name("industroml.json")
    onto = paths.cat("ontology", "gpu-cluster.yaml")
    model = export(json.loads(lp.read_text()), os.path.relpath(onto, out.parent.resolve()))
    out.write_text(json.dumps(model, indent=1, default=str))
    print(f"{out}: {len(model['containers'])} containers, {len(model['assets'])} assets, "
          f"{len(model['interfaces'])} interfaces, {len(model['connections'])} connections")
    if a.industroml_check:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-B", str(INDUSTROML / "ontology.py"), "check", str(out)], env=env,
                           capture_output=True, text=True)
        print((r.stdout + r.stderr).strip()[-3000:])
        sys.exit(r.returncode)


if __name__ == "__main__":
    main()
