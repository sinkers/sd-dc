#!/usr/bin/env python3
"""Emit the design-stage `site-model.json` (cluster-ops/INTERFACE.md, draft 0.1) from a rack layout.

    python3 tools/to_site_model.py out/<name>/layout.json --site site1 [--oob-base 10.100.0.0/16] > site-model.json

Fills the `design` stage only: site, pods, racks (layout ids kept), devices with INTERFACE.md section-2 names and
section-3.2 role enum, rail/su on IB leaves and node ports, interfaces with OS-style names, cables with printed
ids, DPUs per the BlueField-3 mode, and an OOB/BMC address plan. `install` and `bringup` fields are present and
empty (null), as the contract requires. No secrets are ever written; `_ref` fields stay null.
"""
import argparse
import ipaddress
import json
import pathlib
import re
from collections import Counter, defaultdict

ROLE = {  # layout role -> INTERFACE.md 3.2 role enum
    "gpu-node": "gpu-node", "ib-leaf": "ib-leaf", "ib-spine": "ib-spine",
    "eth-leaf": "en-leaf", "eth-spine": "en-spine", "ew-leaf": "en-leaf", "ew-spine": "en-spine",
    "conv-leaf": "en-leaf", "conv-spine": "en-spine", "stor-leaf": "en-leaf", "stor-spine": "en-spine",
    "inband-leaf": "en-leaf", "inband-spine": "en-spine", "border-leaf": "en-border-leaf",
    "oob-leaf": "oob-access", "oob-agg": "oob-agg", "ufm": "ufm", "mgmt-node": "mgmt-node",
    "storage-node": "storage-node", "customer-cpu": "cpu-node", "border-router": "border-router",
    "firewall": "firewall", "rack-pdu": "pdu", "rpdu": "pdu",
}
OS = {"gpu-node": "ubuntu", "mgmt-node": "ubuntu", "cpu-node": "ubuntu", "ib-leaf": "nvos", "ib-spine": "nvos",
      "en-leaf": "cumulus", "en-spine": "cumulus", "en-border-leaf": "cumulus", "oob-access": "cumulus",
      "oob-agg": "cumulus", "ufm": "ufm-appliance", "storage-node": "vast", "border-router": "junos", "firewall": "fortios"}
CABLE_CLASS = {"ib": "ib", "oob": "oob", "power": "pwr"}


def slug(s):
    return re.sub(r"[^a-z0-9-]+", "-", str(s).lower()).strip("-")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("layout")
    ap.add_argument("--site", required=True)
    ap.add_argument("--oob-base", default="10.100.0.0/16", help="OOB/BMC supernet; one /22 per pod")
    a = ap.parse_args()
    L = json.loads(pathlib.Path(a.layout).read_text())
    E = L["equipment"]
    site = slug(a.site)
    rack_of = {r["id"]: r for r in L["racks"]}
    devs = {d["id"]: d for d in L["devices"]}
    cables_of = defaultdict(list)
    for c in L["cables"]:
        cables_of[c["a"]].append(c)
        cables_of[c["b"]].append(c)

    # rail / su of every IB leaf, from what its node-side cables carry
    leaf_rail = defaultdict(Counter)
    node_su = {}
    gpu = [d for d in L["devices"] if d["role"] == "gpu-node"]
    for i, d in enumerate(gpu):
        node_su[d["id"]] = i // L["sizing"]["su_nodes"] + 1
    for c in L["cables"]:
        if c["fabric"] in ("ib", "ew") and devs[c["a"]]["role"] == "gpu-node":
            rail = int(re.match(r"[a-z]+(\d+)", c["a_port"]).group(1))
            leaf_rail[c["b"]][(rail, node_su[c["a"]])] += 1

    # names
    name = {}
    seq = Counter()
    for d in L["devices"]:
        role = ROLE.get(d["role"], d["role"])
        r = d["rack"].lower()
        if role == "gpu-node":
            slots = sorted((x for x in L["devices"] if x["rack"] == d["rack"] and x["role"] == "gpu-node"), key=lambda x: x["u"])
            name[d["id"]] = f"{site}-{r}-n{slots.index(d) + 1}"
        elif role == "ib-leaf" and leaf_rail.get(d["id"]):
            rails = sorted({k[0] for k in leaf_rail[d["id"]]})
            su = sorted({k[1] for k in leaf_rail[d["id"]]})
            name[d["id"]] = f"{site}-ibl-r{''.join(map(str, rails))}-su{'-'.join(map(str, su))}"
        elif role == "oob-access":
            name[d["id"]] = f"{site}-oob-{r}"
        else:
            short = {"ib-spine": "ibs", "en-leaf": "enl", "en-spine": "ens", "ib-leaf": "ibl"}.get(role, role)
            seq[short] += 1
            name[d["id"]] = f"{site}-{short}-{seq[short]:02d}"

    def port_name(dev, port):
        """Layout port -> OS-style interface name (INTERFACE.md section 2)."""
        role = ROLE.get(dev["role"], dev["role"])
        if role == "gpu-node":
            m = re.match(r"(ib|ew)(\d+)(?:\.(\d))?$", port)
            if m:
                return f"ib{int(m.group(2)) - 1}" if not m.group(3) else f"ib{int(m.group(2)) - 1}p{m.group(3)}"
            m = re.match(r"[a-z]+(\d+)$", port)
            if m and port[:-len(m.group(1))] in ("conv", "stor", "inband"):
                k = int(m.group(1)) - 1          # alternate A/B leaves: even -> card 0, odd -> card 1
                return f"bf{k % 2}p{k // 2}"
            m = re.match(r"psu(\d)\.(\d)", port)
            if m:
                return f"PSU{m.group(1)}-{'A' if m.group(2) == '1' else 'B'}"
            return port
        if OS.get(role) == "cumulus" and re.match(r"p\d+$", port):
            k = int(port[1:])
            return f"swp{k}"
        if OS.get(role) == "cumulus" and re.match(r"up\d+$", port):
            return f"swp{64 - int(port[2:]) + 1}"   # uplinks counted down from the top port
        return port

    prefixes, ips = [], []
    supernet = ipaddress.ip_network(a.oob_base)
    pods = sorted({r.get("pod") or "cluster" for r in L["racks"]})
    pod_net = dict(zip(pods, supernet.subnets(new_prefix=22)))
    pod_next = {p: 11 for p in pods}
    for p, net in pod_net.items():
        prefixes.append({"prefix": str(net), "vrf": "oob", "role": "bmc", "pod": f"{site}-p{pods.index(p) + 1}",
                         "gateway": str(net.network_address + 1)})

    devices = []
    for d in L["devices"]:
        e = E[d["equipment"]]
        role = ROLE.get(d["role"], d["role"])
        rk = rack_of[d["rack"]]
        if role == "gpu-node" and rk.get("template") == "R8":
            role = "gpu-node-standby"
        pod = rk.get("pod") or "cluster"
        bmc_ip = None
        if any(c["fabric"] == "oob" and c["a"] == d["id"] and c["a_port"] == "bmc" for c in cables_of[d["id"]]):
            net = pod_net[pod]
            bmc_ip = f"{net.network_address + pod_next[pod]}/{net.prefixlen}"
            pod_next[pod] += 1
            ips.append({"address": bmc_ip, "device": name[d["id"]], "interface": "bmc", "role": "oob",
                        "dns_name": f"{name[d['id']]}-bmc"})
        rails = sorted({k[0] for k in leaf_rail.get(d["id"], {})})
        dev = {
            "name": name[d["id"]], "layout_id": d["id"], "role": role, "manufacturer": e.get("vendor"), "model": e.get("model"),
            "device_type": d["equipment"], "rack": d["rack"], "position": d["u"] or None, "face": "front",
            "rail": rails if rails else None, "su": node_su.get(d["id"]), "os": OS.get(role.replace("-standby", "")),
            "serial": None, "asset_tag": None, "os_version": None, "firmware_profile": None,
            "bmc": {"mac": None, "ip": bmc_ip, "redfish_system_id": None, "protocol": "redfish",
                    "credential_ref": None, "initial_password_ref": None},
            "boot": {"mac": None, "interface": None, "mode": "uefi-http" if role.startswith("gpu-node") else None},
            "root_disk": None,
        }
        if role.startswith("gpu-node"):
            cards = sum(p["count"] for p in e.get("ports", []) if p.get("fabric_role") == "converged" and "BlueField" in str(p.get("nic", ""))) // 2
            dev["dpus"] = [{"slot": k, "mode": L["sizing"].get("bf3_mode", "nic"), "bmc": {"mac": None, "ip": None},
                            "oob_mac": None, "name": f"{name[d['id']]}-dpu{k + 1}" if L["sizing"].get("bf3_mode") == "dpu" else None}
                           for k in range(cards)]
        devices.append(dev)

    cables = []
    n_by = Counter()
    for c in L["cables"]:
        cls = CABLE_CLASS.get(c["fabric"], "en")
        n_by[cls] += 1
        da, db = devs[c["a"]], devs[c["b"]]
        cables.append({
            "id": f"{site}-{cls}-{n_by[cls]:05d}", "layout_id": c["id"],
            "a": {"device": name[c["a"]], "port": port_name(da, c["a_port"]),
                  "termination": "powerport" if c["kind"] == "power" else "interface"},
            "b": {"device": name[c["b"]], "port": port_name(db, c["b_port"]),
                  "termination": "poweroutlet" if c["kind"] == "power" else "interface"},
            "protocol": "power" if c["kind"] == "power" else ("ib" if c["fabric"] == "ib" else "ethernet"),
            "media": {"oob": "cat6a", "power": "power"}.get(c["fabric"], "smf"),
            "pn": None, "length_m": c.get("length_m"), "color": None, "status": "planned",
        })

    model = {
        "schema": "cluster-ops/site-model@0.1 (design stage)",
        "generated_from": {"layout": a.layout, "architecture": L["architecture"]["id"], "sizing": L["sizing"]},
        "site": {"slug": site, "name": site.upper(), "timezone": None},
        "pods": [{"slug": f"{site}-p{i + 1}", "name": p, "site": site} for i, p in enumerate(pods)],
        "racks": [{"name": r["id"], "pod": f"{site}-p{pods.index(r.get('pod') or 'cluster') + 1}", "row": None,
                   "position": None, "template": r["template"], "u_height": r["rack_u"],
                   "pdus": [{"name": name[z["device"]], "model": E[z["equipment"]]["model"], "feed": "ABCD"[k % 4],
                             "ip": None, "mac": None} for k, z in enumerate(x for x in r["zero_u"] if x["role"] == "rack-pdu")]}
                  for r in L["racks"]],
        "devices": devices,
        "cables": cables,
        "ip_plan": {"prefixes": prefixes, "ip_addresses": ips, "vlans": [], "vrfs": [{"name": "oob"}], "asns": [],
                    "services": {}},
        "open_items": ["in-band, storage, tenant and loopback prefixes not generated yet",
                       "Q3400 NVOS port names (INTERFACE.md 8.5) and host netdev names (8.2) to confirm",
                       "cable media, part numbers and lengths need stage-4 rack positions"],
    }
    print(json.dumps(model, indent=1))


if __name__ == "__main__":
    main()
