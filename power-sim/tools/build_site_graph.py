#!/usr/bin/env python3
"""Build the live site graph: the 40 MW IndustroML model joined to the dcforge racks.

    python3 power-sim/tools/build_site_graph.py \
        --model <industroml>/examples/models/rd110_40mw.yaml \
        --racks reference-sites/rd110-40mw/layout/racks.json \
        --out power-sim/model/dtpower/data/site/rd110_40mw.json

Needs PyYAML (this tool only; the runtime reads the JSON with the standard library).

What it writes, for the live runtime (dtpower.live):

- every electrical asset in the model, with its kind, ratings, nominal voltage,
  sheet, and the cable that feeds it (connection id, so a drawing can tag it);
- each asset's sources, marked normal or standby: a main board's generator and a
  critical board's static bypass are standby; everything else with more than one
  source (A/B-fed plant) shares its load equally;
- the AI racks from racks.json, each fed from its four busways (A-D), and the
  network and storage racks, spread over the rack groups of their hall;
- an impedance for every feeding cable and busway. RD110 publishes cable sizes for
  none of the LV circuits, so these are estimates from the breaker rating (parallel
  240 mm2 Cu cables at about 400 A each) and a typical run length, labelled as such.
  11 kV cables are sized for the transformer at either end (3c 95 mm2 up to 200 A,
  else parallel 3c 300 mm2 at about 400 A each); an 11 kV board's own breakers
  connect to it by busbar.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import yaml

ELECTRICAL = {"utility_supply", "transformer", "switchboard", "breaker", "acb_breaker", "mccb_breaker", "ups",
              "busbar_section", "generator", "load", "cdu", "chiller", "crah", "pump"}
BREAKERS = {"breaker", "acb_breaker", "mccb_breaker"}
PLANT = {"cdu", "chiller", "crah", "pump", "load"}

# Cable estimates. Cu XLPE at 90 C, ohm/km: (R, X).
CU_240 = (0.0977, 0.080)
CU_95_11KV = (0.247, 0.110)
CU_300_11KV = (0.0769, 0.095)   # 3c 300 mm2 Cu 11 kV: IEC 60228 0.0601 ohm/km x 1.28 for 90 C; X estimate
MV_A_PER_300 = 400.0             # amps per 3c 300 mm2 11 kV cable in a parallel set (estimate)
MV_RUN_M = {"intake_secondary": 30, "feeder": 200}   # intake transformer beside the MV room; feeders to blocks
BUSWAY_800A_PER_M = (0.000080, 0.000030)    # ohm/m per phase, typical 800 A Cu busway (estimate)
RACK_TAPOFF = (1.47, 0.090)                  # 16 mm2 Cu, ohm/km, tap-off to a rack feed (estimate)
RUN_M = {"tx_secondary": 15, "ups": 20, "busway_feed": 25, "plant": 40, "default": 20}
BUSWAY_M = 30                                # one rack group's busway run (estimate)
RACK_FEED_M = 5


def load(path):
    return yaml.safe_load(Path(path).read_text())


def nominal_v(a, parent_v):
    at = a.get("attributes", {})
    if a["kind"] == "transformer":
        return float(at.get("secondary_voltage_v", parent_v))
    return float(at.get("voltage_v", parent_v))


def rating(a):
    at = a.get("attributes", {})
    out = {}
    for k in ("rating_a", "trip_a", "current_a", "power_kw", "power_kva", "impedance_pct", "frame_a"):
        if k in at and at[k] is not None:
            out[k] = float(at[k])
    return out


def cable_estimate(child, parent, v):
    """(R, X) ohms per phase of the cable feeding `child`, and the basis text."""
    kind = child["kind"]
    if v > 50000:
        return [0.0, 0.0], "110 kV line entry: not modelled"
    if v > 1000:
        # A board's own breakers (incomers, ties, feeders) connect to it by busbar, not cable.
        if kind == "switchboard" or parent["kind"] == "switchboard":
            return [0.0, 0.0], "internal to the board"
        # Size the cable for what it carries: the transformer at either end, else the breaker rating.
        tx = parent if parent["kind"] == "transformer" else child if kind == "transformer" else None
        kva = rating(tx).get("power_kva") if tx else None
        amps = kva * 1000 / (math.sqrt(3) * v) if kva else (rating(parent).get("rating_a") or 630.0)
        run = MV_RUN_M["intake_secondary"] if parent["kind"] == "transformer" else MV_RUN_M["feeder"]
        km = run / 1000
        if amps <= 200:
            return ([CU_95_11KV[0] * km, CU_95_11KV[1] * km],
                    f"estimate: 1 x 3c 95 mm2 Cu 11 kV for {amps:.0f} A, {run} m")
        n = math.ceil(amps / MV_A_PER_300)
        return ([CU_300_11KV[0] * km / n, CU_300_11KV[1] * km / n],
                f"estimate: {n} x 300 mm2 Cu 3-core 11 kV cables in parallel for {amps:.0f} A, {run} m")
    if parent["kind"] in BREAKERS:
        amps = rating(parent).get("rating_a") or rating(parent).get("trip_a") or 400.0
        if kind == "switchboard" and parent["attributes"].get("designation", "").startswith(("TX", "MECH TX", "GEN", "MECH GEN")):
            run = RUN_M["tx_secondary"]
        elif kind == "ups" or "UPS" in parent["attributes"].get("designation", ""):
            run = RUN_M["ups"]
        elif kind == "busbar_section":
            run = RUN_M["busway_feed"]
        elif kind in PLANT:
            run = RUN_M["plant"]
        else:
            run = RUN_M["default"]
        n = max(1, math.ceil(amps / 400.0))
        km = run / 1000
        return ([CU_240[0] * km / n, CU_240[1] * km / n],
                f"estimate: {n} x 240 mm2 Cu per phase for {amps:.0f} A, {run} m")
    return [0.0, 0.0], "internal to the board"


def build(model_path, racks_path):
    m = load(model_path)
    rk = json.loads(Path(racks_path).read_text())
    A = {a["id"]: a for a in m["assets"] if a["kind"] in ELECTRICAL}
    I = {i["id"]: i for i in m["interfaces"]}
    sources = defaultdict(list)            # child -> [(parent, connection id)]
    tie_conns = {c["id"] for c in m["connections"] if c.get("attributes", {}).get("tie")}
    for c in m["connections"]:
        fa, ta = I[c["from"]]["asset"], I[c["to"]]["asset"]
        if fa in A and ta in A:
            sources[ta].append((fa, c["id"]))

    def standby(parent):
        a = A[parent]
        des = a.get("attributes", {}).get("designation", "")
        if "BYP" in des:
            return True
        ups = [p for p, _ in sources.get(parent, [])]
        return any(A[p]["kind"] == "generator" for p in ups)

    # nominal voltages, top-down from the roots
    roots = [aid for aid in A if not sources.get(aid)]
    children = defaultdict(list)
    for ch, srcs in sources.items():
        for p, cid in srcs:
            children[p].append(ch)
    vnom = {}
    order = []
    stack = [(r, None) for r in roots]
    while stack:
        aid, pv = stack.pop()
        if aid in vnom:
            continue
        a = A[aid]
        v = nominal_v(a, pv if pv is not None else 400.0)
        vnom[aid] = v
        order.append(aid)
        for ch in children[aid]:
            stack.append((ch, v))

    nodes = []
    for aid in order:
        a = A[aid]
        at = a.get("attributes", {})
        srcs = []
        for p, cid in sources.get(aid, []):
            z, basis = cable_estimate(a, A[p], vnom[p] if A[p]["kind"] != "transformer" else vnom[p])
            normally_open = cid in tie_conns or "TIE" in p
            if normally_open:
                z, basis = [0.0, 0.0], "bus coupler: internal to the board"
            srcs.append({"id": p, "conn": cid, "standby": standby(p) or normally_open, "normally_open": normally_open,
                         "z_ohm": z, "z_basis": basis})
        node = {
            "id": aid, "name": a.get("name", aid), "kind": a["kind"], "v_nom": vnom[aid],
            "block": at.get("block"), "sheet": a.get("schematic", {}).get("sheet"),
            "rating": rating(a), "sources": srcs,
        }
        if a["kind"] == "transformer":
            node["v_primary"] = float(at.get("primary_voltage_v", 0))
            z = float(at.get("impedance_pct", 6.0))
            xr = 30.0 if float(at.get("power_kva", 0)) > 10000 else 8.0
            r = z / math.sqrt(1 + xr * xr)
            node["z_pct"] = [round(r, 4), round(r * xr, 4)]
            node["z_basis"] = f"{z} % from the model, X/R {xr:g} assumed"
            kva = float(at.get("power_kva", 0))
            node["loss"] = {"no_load_pct": 0.1 if kva > 10000 else 0.15, "load_pct": 0.5 if kva > 10000 else 1.0,
                            "basis": "estimate: typical no-load and full-load copper loss for the rating"}
        if a["kind"] == "busbar_section":
            node["z_ohm"] = [BUSWAY_800A_PER_M[0] * BUSWAY_M, BUSWAY_800A_PER_M[1] * BUSWAY_M]
            node["z_basis"] = f"estimate: 800 A Cu busway, {BUSWAY_M} m run"
            node["rack_group"] = at.get("rack_group")
        if a["kind"] in PLANT and a["kind"] != "load" or (a["kind"] == "load" and "RACK-GROUP" not in aid):
            # plant rating: the feeding breakers, at 400 V, pf 0.9, 80 % continuous (estimate)
            amps = sum((rating(A[p]).get("rating_a") or rating(A[p]).get("trip_a") or 0) for p, _ in sources.get(aid, []))
            nsrc = max(1, len(sources.get(aid, [])))
            node["plant_kw"] = round(math.sqrt(3) * 400 * (amps / nsrc) * 0.9 * 0.8 / 1000, 1)
            node["plant_basis"] = "estimate: feeding breaker rating x 400 V x pf 0.9 x 80 %"
        nodes.append(node)

    # racks
    racks = []
    for r in rk["racks"]:
        block = int(r["hall"][1:])
        feeds = []
        for f in r["busway_feeds"]:
            bw = f"B{block}-{f['rd110_busway']}"
            assert bw in A, bw
            feeds.append({"busway": f["busway"], "node": bw, "feeds": f["feeds"], "feed_a": f["feed_a"],
                          "ups_lineup": f["ups_lineup"], "shelf_u": f["power_shelf_u"]})
        racks.append({"id": r["id"], "hall": r["hall"], "block": block, "row": r["row"], "position": r["position"],
                      "x_mm": r["x_mm"], "y_mm": r["y_mm"], "front": r["front"], "su": r["su"],
                      "group": f"B{block}-RACK-GROUP-{r['rd110_rack_group'].split('RACKS-')[1]}",
                      "max_kw": r["max_kw"], "idle_kw": r["idle_kw"], "shelves": r["power_shelves"],
                      "psus_per_shelf": r["psus_per_shelf"], "psu_kw": r["psu_kw"], "feeds": feeds,
                      "z_feed_ohm": [RACK_TAPOFF[0] * RACK_FEED_M / 1000, RACK_TAPOFF[1] * RACK_FEED_M / 1000]})
    # support racks: spread over their hall's rack groups, fed from all four busways of the group
    groups = defaultdict(list)
    for n in nodes:
        if n["kind"] == "busbar_section":
            groups[(n["block"], n["rack_group"])].append(n["id"])
    support = []
    by_hall = defaultdict(list)
    for s in rk["support_racks"]:
        by_hall[s["hall"]].append(s)
    for hall, items in by_hall.items():
        block = int(hall[1:])
        keys = sorted(k for k in groups if k[0] == block)
        for i, s in enumerate(items):
            key = keys[i % len(keys)]
            support.append({"id": s["id"], "hall": hall, "block": block, "row": s["row"], "position": s["position"],
                            "type": s["type"], "title": s["title"], "design_kw": s["design_kw"],
                            "typical_kw": s["typical_kw"] or s["design_kw"] * 0.5,
                            "busways": sorted(groups[key]),
                            "group": f"B{block}-RACK-GROUP-{key[1].split('RACKS-')[1]}"})
    return {
        "schema": "sd-dc/live-site-graph@1",
        "source": {"model": Path(model_path).name, "racks": "reference-sites/rd110-40mw/layout/racks.json",
                   "note": "Generated by power-sim/tools/build_site_graph.py; do not hand-edit."},
        "estimates": {
            "cables": "LV cable sizes and runs are not in RD110: parallel 240 mm2 Cu per 400 A of breaker rating, "
                      "runs of 15-40 m by circuit type",
            "busway": f"800 A Cu busway, {BUSWAY_800A_PER_M[0] * 1000:.3f} mohm/m, {BUSWAY_M} m per rack group",
            "transformers": "impedance from the model; X/R, no-load and copper loss assumed",
            "plant": "plant kW from the feeding breaker rating",
        },
        "nodes": nodes, "racks": racks, "support": support,
        "profile": {"view": {"title": "40 MW site, live", "subtitle": "Four RD110 blocks, 192 GB300 NVL72 racks, every pod training or serving"},
                    "rack": RACK_PROFILE},
    }


# what the hall view shows about each rack (line rates published; elevation an estimate)
RACK_PROFILE = {
    "name": "GB300 NVL72",
    "gpus": 72,
    "nvlink_tbps": 130,
    "scaleout_gbps_per_gpu": 800,
    "source": "NVIDIA published: 130 TB/s NVLink per NVL72 rack, one 800 Gb/s ConnectX-8 SuperNIC per GPU",
    "elevation": {
        "shelf_u": [
            42,
            41,
            40,
            39,
            9,
            8,
            7,
            6
        ],
        "compute_u": [
            37,
            36,
            35,
            34,
            33,
            32,
            31,
            30,
            29,
            28,
            18,
            17,
            16,
            15,
            14,
            13,
            12,
            11
        ],
        "switch_u": [
            27,
            26,
            25,
            24,
            23,
            22,
            21,
            20,
            19
        ],
        "note": "estimate, after the MGX NVL72 front view"
    }
}

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--racks", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    g = build(a.model, a.racks)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(g, separators=(",", ":")))
    kinds = defaultdict(int)
    for n in g["nodes"]:
        kinds[n["kind"]] += 1
    print(f"{a.out}: {len(g['nodes'])} assets {dict(kinds)}, {len(g['racks'])} AI racks, "
          f"{len(g['support'])} support racks")


if __name__ == "__main__":
    main()
