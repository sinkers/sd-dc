#!/usr/bin/env python3
"""Write racks.json (power-simulation input) from the dcforge hall layout.

    python3 reference-sites/rd110-40mw/layout/make_racks.py [layout.json] [-o racks.json]

The site is four copies of one RD110 block, so the one dcforge hall layout (layout.json) is instanced as halls H1-H4.
Every AI rack (GB300 NVL72) is listed with its hall, row, RD110 rack group, busway feeds (A-D), UPS lineups, max_kw
and idle_kw. Support racks (dcforge network, management and storage racks) are listed separately with dcforge's own
design and typical kW. Standard library only; never hand-edit racks.json, re-run this.
"""
import argparse
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
HALLS = ["H1", "H2", "H3", "H4"]
MAX_KW = 142.0
IDLE_FRACTION = 0.30
LINEUPS = ["A", "B", "C", "D"]
# RD110 one-line (RD110_2.2 Elec Oneline R0): in every rack group, busway 4 is fed from lineup A, 3 from B, 1 from C,
# 2 from D (traced breaker by breaker to UPS-1x..3x of each lineup in the IndustroML reading of the one-line).
RD110_BUSWAY_NO = {"A": 4, "B": 3, "C": 1, "D": 2}
RD110_GROUPS = ["1-16", "17-32", "33-48", "49-64", "65-80", "81-96"]
# breaker on IT Critical SWBD <lineup> feeding each busway, as read from the one-line (names as in the IndustroML reading)
RD110_BREAKER = {
    "BUSWAY-R1-16-1": "CB-AIIT-1_1C", "BUSWAY-R1-16-2": "CB-AIIT-1_1D", "BUSWAY-R1-16-3": "CB-AIIT-1_1B",
    "BUSWAY-R1-16-4": "CB-AIIT-1_1A", "BUSWAY-R17-32-1": "CB-AIIT-1_2C", "BUSWAY-R17-32-2": "CB-AIIT-1_2D",
    "BUSWAY-R17-32-3": "CB-AIIT-1_2B", "BUSWAY-R17-32-4": "CB-AIIT-1_2A", "BUSWAY-R33-48-1": "CB-AIIT-2_1C",
    "BUSWAY-R33-48-2": "CB-AIIT-2_2D", "BUSWAY-R33-48-3": "CB-AIIT-2_1B", "BUSWAY-R33-48-4": "CB-AIIT-2_1A",
    "BUSWAY-R49-64-1": "CB-AIIT-2_2C", "BUSWAY-R49-64-2": "CB-AIIT-2_1D", "BUSWAY-R49-64-3": "CB-AIIT-2_2B",
    "BUSWAY-R49-64-4": "CB-AIIT-2_2A", "BUSWAY-R65-80-1": "CB-AIIT-3_2C-DUP2", "BUSWAY-R65-80-2": "CB-AIIT-3_2D",
    "BUSWAY-R65-80-3": "CB-AIIT-3_1B", "BUSWAY-R65-80-4": "CB-AIIT-3_1A", "BUSWAY-R81-96-1": "CB-AIIT-3_2C",
    "BUSWAY-R81-96-2": "CB-AIIT-3_1D", "BUSWAY-R81-96-3": "CB-AIIT-3_2B", "BUSWAY-R81-96-4": "CB-AIIT-3_2A",
}

SOURCES = {
    "max_kw": "142 kW per GB300 NVL72 rack: RD110 one-line ('AI racks (142 kW)') and NVIDIA Enterprise RA NVL72 AI "
              "Factory ('up to 142 kW per rack', https://docs.nvidia.com/reference-architectures/nvl72-ai-factory/); "
              "dcforge catalogue nvidia-gb300-nvl72-rack power.nameplate_kw = 142",
    "idle_kw": "estimate: 0.30 x max_kw. GB300 idle power is not published; NVIDIA says racks swing from 'idle ... "
               "around 30% to 100%' (https://developer.nvidia.com/blog/building-the-800-vdc-ecosystem-for-efficient-"
               "scalable-ai-factories). See power-sim/docs/research/nvl72-power-smoothing.md row 59",
    "busway_feeds": "RD110 one-line: each AI rack 8 x 63 A, two from each of busways A-D. dcforge request "
                    "power.trains A-D, rack_feed from-trains: power shelves split into four contiguous pairs, one per "
                    "train (layout.json devices[].train)",
    "ups_lineup": "RD110: four lineups A-D, each 3 x 1 MW Galaxy VXL UPS; every AI rack draws from all four",
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("layout", nargs="?", default=str(HERE / "layout.json"))
    ap.add_argument("-o", "--out", default=str(HERE / "racks.json"))
    a = ap.parse_args()
    L = json.loads(pathlib.Path(a.layout).read_text())
    rows = L["hall"]["rows"]
    compute_rows = [r for r in rows if all(x.startswith("C") for x in r["racks"])]
    if len(compute_rows) != 6 or any(len(r["racks"]) != 8 for r in compute_rows):
        raise SystemExit("expected six compute rows of eight GB300 NVL72 racks (request hall.racks_per_row = 8)")
    group_of_row = {r["id"]: k + 1 for k, r in enumerate(compute_rows)}
    rack_by = {r["id"]: r for r in L["racks"]}
    shelves = {}
    for d in L["devices"]:
        if d.get("role") == "power-shelf":
            shelves.setdefault(d["rack"], []).append({"device": d["id"], "u": d.get("u"), "train": d.get("train")})

    ai, support = [], []
    for h in HALLS:
        for row in rows:
            for idx, rid in enumerate(row["racks"], 1):
                r = rack_by[rid]
                pos = r["position"]
                feeds_by_train = {}
                for s in sorted(shelves.get(rid, []), key=lambda s: -s["u"]):
                    feeds_by_train.setdefault(s["train"], []).append(s["u"])
                if rid.startswith("C"):
                    g = group_of_row[row["id"]]
                    if sorted(feeds_by_train) != LINEUPS or any(len(v) != 2 for v in feeds_by_train.values()):
                        raise SystemExit(f"{rid}: power shelves are not two per train A-D: {feeds_by_train}")
                    ai.append({
                        "id": f"{h}-{rid}",
                        "hall": h,
                        "dcforge_rack": rid,
                        "row": row["id"],
                        "position": idx,
                        "x_mm": pos["x_mm"], "y_mm": pos["y_mm"], "front": pos["front"],
                        "su": r.get("su"),
                        "rack_group": g,
                        "rd110_rack_group": f"RACKS-{RD110_GROUPS[g - 1]}",
                        "busway_feeds": [
                            {"busway": t, "dcforge_busway": f"{h}-BW-{row['id']}{t}",
                             "rd110_busway": f"BUSWAY-R{RD110_GROUPS[g - 1]}-{RD110_BUSWAY_NO[t]}",
                             "rd110_breaker": RD110_BREAKER[f"BUSWAY-R{RD110_GROUPS[g - 1]}-{RD110_BUSWAY_NO[t]}"],
                             "rd110_switchboard": f"IT-CRITICAL-SWBD-{t}",
                             "ups_lineup": t, "feeds": 2, "feed_a": 63, "power_shelf_u": feeds_by_train[t]}
                            for t in LINEUPS],
                        "ups_lineup": list(LINEUPS),
                        "power_shelves": 8, "psus_per_shelf": 6, "psu_kw": 5.5, "redundancy": "N+N (4+4 shelves)",
                        "max_kw": MAX_KW,
                        "idle_kw": round(MAX_KW * IDLE_FRACTION, 1),
                    })
                else:
                    t = r["totals"]
                    support.append({
                        "id": f"{h}-{rid}", "hall": h, "dcforge_rack": rid, "row": row["id"], "position": idx,
                        "type": r["template"], "title": r.get("title"),
                        "ups_lineup": sorted(feeds_by_train) or r.get("power_trains") or list(LINEUPS),
                        "design_kw": t.get("design_kw"), "nameplate_kw": t.get("nameplate_kw"),
                        "typical_kw": t.get("typical_kw"), "typical_kw_partial": t.get("typical_kw_partial"),
                    })

    per_hall = {}
    for h in HALLS:
        a_ = [x for x in ai if x["hall"] == h]
        s_ = [x for x in support if x["hall"] == h]
        per_hall[h] = {"ai_racks": len(a_), "gpus": 72 * len(a_), "ai_max_kw": round(sum(x["max_kw"] for x in a_), 2),
                       "ai_idle_kw": round(sum(x["idle_kw"] for x in a_), 2), "support_racks": len(s_),
                       "support_design_kw": round(sum(x["design_kw"] or 0 for x in s_), 2),
                       "it_design_kw_dcforge": L["totals"]["design_kw"]}
    out = {
        "schema": "sd-dc/rd110-40mw-racks@1",
        "note": "Four identical halls, each one dcforge layout of one Schneider Electric RD110 block. AI racks use "
                "142 kW (max_kw) throughout. Generated by make_racks.py from layout.json; do not hand-edit.",
        "rack_kw_basis": "142 kW",
        "sources": SOURCES,
        "layout": {"architecture": L["architecture"]["id"], "request": "request.json", "sus_per_hall": L["sizing"]["sus"]},
        "halls": per_hall,
        "site": {"ai_racks": len(ai), "gpus": 72 * len(ai), "ai_max_kw": round(sum(x["max_kw"] for x in ai), 2),
                 "ai_idle_kw": round(sum(x["idle_kw"] for x in ai), 2), "support_racks": len(support),
                 "support_design_kw": round(sum(x["design_kw"] or 0 for x in support), 2),
                 "it_design_kw_dcforge": round(L["totals"]["design_kw"] * len(HALLS), 2)},
        "racks": ai,
        "support_racks": support,
    }
    pathlib.Path(a.out).write_text(json.dumps(out, indent=1) + "\n")
    print(f"{a.out}: {len(ai)} AI racks, {len(support)} support racks, {len(HALLS)} halls")


if __name__ == "__main__":
    main()
