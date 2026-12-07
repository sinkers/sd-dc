#!/usr/bin/env python3
"""Consistency tests for layout.mgmt (TOOLKIT section 11) over out/*/layout.json.

    tools/test_mgmt.py [out/<x>/layout.json ...]

1. every device id in mgmt.servers[].device_ids exists and uses the chosen model as its equipment
   (model 'appliance' rows must say why they are not placed);
2. every management host (mgmt.servers device ids, hypervisor hosts) appears in software.hosts;
3. every VM's host_device is a hypervisor device listed in software.hosts with that VM.
Exit 1 on any failure.
"""
import json
import pathlib
import sys
import pathlib as _pl  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))  # tools/ (the refarch package)
from refarch import paths  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


def check(path):
    l = json.loads(pathlib.Path(path).read_text())
    m = l.get("mgmt")
    errs = []
    if not m or m.get("status"):
        return errs
    devs = {d["id"]: d for d in l["devices"]}
    hosts = {h["device"]: h for h in ((l.get("software") or {}).get("hosts") or [])}
    for s in m.get("servers") or []:
        if s["model"] == "appliance":
            if not s.get("device_ids") and not s.get("not_placed"):
                errs.append(f"{s['role']}: appliance neither placed nor explained")
            continue
        for did in s.get("device_ids") or []:
            d = devs.get(did)
            if not d:
                errs.append(f"{s['role']}: device {did} missing")
                continue
            if s["model"] and d["equipment"] != s["model"]:
                errs.append(f"{s['role']}: {did} uses {d['equipment']}, chosen {s['model']}")
            if did not in hosts:
                errs.append(f"{s['role']}: {did} not in software.hosts")
        if s["model"] and len(s.get("device_ids") or []) != s["count"]:
            errs.append(f"{s['role']}: {len(s.get('device_ids') or [])} devices for count {s['count']}")
    for v in m.get("vms") or []:
        h = hosts.get(v.get("host_device"))
        if not h or v["name"] not in (h.get("vms") or []):
            errs.append(f"VM {v['name']}: host {v.get('host_device')} missing in software.hosts")
    return errs


def main(paths):
    paths = paths or sorted(str(p) for p in (paths.out_dir()).glob("*/layout.json"))
    bad = 0
    for p in paths:
        e = check(p)
        bad += len(e)
        print(f"{'FAIL' if e else 'ok  '} {p}" + "".join(f"\n       {x}" for x in e[:8]))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
