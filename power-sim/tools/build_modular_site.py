#!/usr/bin/env python3
"""Build a live site graph and its block layout for a modular campus, from a short spec.

    python3 power-sim/tools/build_modular_site.py --spec site.spec.json --out site.json
    (writes site.json and site.plan.json; load it with DTPOWER_SITE=site.json)

For sites described by module type and count rather than by a one-line: buildings
of identical bays ("modules"), each bay with its own power trains (an MV/LV
transformer, a generator and a battery in one unit), cooling plant and racks.
The spec can live outside this repository (a private site); nothing site-specific
is in this file.

Spec (JSON, schema "dtpower/modular-site@1"):

    intake        {"sections": ["A","B","C"], "lines"?: ["1","2"], "hv_v", "mv_v", "lv_v"? (default 400), "split_secondary"? (bool), "tx_kva", "tx_z_pct", "basis"}
                  a transmission transformer and MV switchboard per section, each fed from its own utility
                  supply, or from the incoming lines in turn when "lines" is given;
                  each MV board has a normally open alternative incomer from the next section's
                  transformer (N-1 on the transformers)
    module_types  {name: {"label", "racks", "rack": {max_kw, idle_kw, shelves, psus_per_shelf, psu_kw},
                          "support_kw", "ptu": {"count", "spare", "kva", "battery_kw", "z_pct", "label", "plural"},
                          "plant": [{"kind", "label", "count", "duty_kw", "elec_kw", "where": "north|roof|south"}]}}
    buildings     [{"id", "label", "x", "y", "w", "h", "bay_m", "end_bay_m", "end_bay": "east|west",
                    "yard_north_m", "yard_south_m", "modules": [type, ...]}]   (positions in metres, site frame)
    house         {"groups", "gens_per_group", "kva"}       site services generators (shown, not loaded)
    site          {"w", "h", "substation": {"x","y","w","h"}, "areas": [{"id","label","x","y","w","h"}]}
    profile       copied into the graph as-is (the year simulation's "site_year" block)

Simplifications, written into the graph's "estimates": racks in a module are lumped
into one entry per group of four power trains (`count` racks in lock-step, fed A-D
from those four trains' busways); plant takes its share of the site's mechanical
load in proportion to its electrical rating; cable impedances are estimates.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

CU_240 = (0.0977, 0.080)          # ohm/km, Cu XLPE 90 C
AL_400_33KV = (0.0778, 0.105)     # ohm/km, 1c 400 mm2 Al 33 kV trefoil (estimate)
MV_FEEDER_KM = 0.4
RACK_TAPOFF = (1.47, 0.090)
LETTERS = "ABCD"


def lv_cable(amps: float, run_m: float) -> tuple[list[float], str]:
    n = max(1, math.ceil(amps / 400.0))
    km = run_m / 1000
    return [CU_240[0] * km / n, CU_240[1] * km / n], f"estimate: {n} x 240 mm2 Cu per phase for {amps:.0f} A, {run_m:g} m"


def tx_node(nid, name, kva, v1, v2, z, block, sheet, sources):
    xr = 30.0 if kva > 10000 else 8.0
    r = z / math.sqrt(1 + xr * xr)
    return {"id": nid, "name": name, "kind": "transformer", "v_nom": v2, "v_primary": v1, "block": block,
            "sheet": sheet, "rating": {"power_kva": float(kva), "impedance_pct": float(z)}, "sources": sources,
            "z_pct": [round(r, 4), round(r * xr, 4)], "z_basis": f"{z} % (spec), X/R {xr:g} assumed",
            "loss": {"no_load_pct": 0.1 if kva > 10000 else 0.15, "load_pct": 0.5 if kva > 10000 else 1.0,
                     "basis": "estimate: typical no-load and full-load copper loss for the rating"}}


def src(nid, z=(0.0, 0.0), basis="internal", standby=False, normally_open=False):
    return {"id": nid, "conn": None, "standby": standby, "normally_open": normally_open, "z_ohm": list(z),
            "z_basis": basis}


def build(spec: dict) -> tuple[dict, dict]:
    it = spec["intake"]
    secs = it["sections"]
    hv, mv = float(it["hv_v"]), float(it["mv_v"])
    LV = float(it.get("lv_v", 400.0))       # LV distribution, line to line
    nodes = []
    lines = it.get("lines") or secs
    for ln in lines:
        nodes.append({"id": f"GRID-{ln}", "name": f"{hv / 1000:g} kV supply {ln}", "kind": "utility_supply",
                      "v_nom": hv, "block": None, "sheet": "INTAKE", "rating": {}, "sources": []})
    # Each transformer feeds one 33 kV board, or two with split secondaries
    # (220/33/33 kV, each winding half the rating). A board's normally open
    # alternative incomer comes from a different transformer: the next one for a
    # single winding; for split windings, winding 1 pairs with the next unit's
    # winding 2 and winding 2 with the one after's winding 1, so a trip shares
    # the lost boards between both survivors.
    split = bool(it.get("split_secondary"))
    nw = 2 if split and len(secs) > 1 else 1
    wkva = float(it["tx_kva"]) / nw
    boards = []                                  # (board section, transformer unit, winding node)
    for i, s in enumerate(secs):
        ln = lines[i % len(lines)]
        unit = f"TX-HV-{s}"
        for w in range(nw):
            b = f"{s}{w + 1}" if nw > 1 else s
            wid = f"{unit}{w + 1}" if nw > 1 else unit
            name = (f"{hv / 1000:g}/{mv / 1000:g}/{mv / 1000:g} kV transformer {s}, winding {w + 1}" if nw > 1
                    else f"{hv / 1000:g}/{mv / 1000:g} kV transformer {s}")
            tx = tx_node(wid, name, wkva, hv, mv, it.get("tx_z_pct", 12.0), None, "INTAKE",
                         [src(f"GRID-{ln}", basis="line entry: not modelled")])
            if nw > 1:
                tx["unit"] = unit
            nodes.append(tx)
            nodes.append({"id": f"CB-MV-INC-{b}", "name": f"MV incomer {b}", "kind": "breaker", "v_nom": mv, "block": None,
                          "sheet": "INTAKE", "rating": {}, "sources": [src(wid)]})
            boards.append((b, i, w))
    n = len(secs)
    for b, i, w in boards:
        if n > 1:
            if nw > 1:
                j, aw = (i + 1 + w) % n, 1 - w
                alt, alt_node = f"{secs[j]}{aw + 1}", f"TX-HV-{secs[j]}{aw + 1}"
            else:
                alt = secs[(i + 1) % n]
                alt_node = f"TX-HV-{alt}"
            nodes.append({"id": f"CB-MV-ALT-{b}", "name": f"MV alternative incomer {b} (from {alt})", "kind": "breaker",
                          "v_nom": mv, "block": None, "sheet": "INTAKE", "rating": {}, "sources": [src(alt_node)]})
        board_src = [src(f"CB-MV-INC-{b}")]
        if n > 1:
            board_src.append(src(f"CB-MV-ALT-{b}", basis="normally open alternative incomer", standby=True,
                                 normally_open=True))
        nodes.append({"id": f"MV-SWBD-{b}", "name": f"{mv / 1000:g} kV switchboard {b}", "kind": "switchboard",
                      "v_nom": mv, "block": None, "sheet": "INTAKE", "rating": {}, "sources": board_src})
    secs = [b for b, _, _ in boards]             # trains spread over the boards

    racks, support = [], []
    plan_buildings = []
    block = 0
    ptu_i = 0                                    # spreads trains over the MV sections
    for b in spec["buildings"]:
        bid = b["id"]
        bay, end = float(b["bay_m"]), float(b.get("end_bay_m", 0))
        yn, ys = float(b.get("yard_north_m", 0)), float(b.get("yard_south_m", 0))
        mods = b["modules"]
        modules_plan = []
        for mi, mt in enumerate(mods, start=1):
            block += 1
            T = spec["module_types"][mt]
            mid = f"{bid}-M{mi:02d}"
            sheet = f"{bid} M{mi:02d}"
            P = T["ptu"]
            pn = P.get("label", "PTU")
            kva, bkw = float(P["kva"]), float(P.get("battery_kw", P["kva"] * 0.9))
            amps_lv = kva * 1000 / (math.sqrt(3) * LV)
            buses = []
            for k in range(1, P["count"] + 1):
                sec = secs[ptu_i % len(secs)]
                ptu_i += 1
                p = f"{mid}-P{k}"
                nodes.append({"id": f"CB-{p}", "name": f"{mid} {pn} {k} MV feeder", "kind": "breaker", "v_nom": mv,
                              "block": block, "sheet": sheet, "rating": {}, "sources": [src(f"MV-SWBD-{sec}")]})
                nodes.append(tx_node(f"TX-{p}", f"{mid} {pn} {k} transformer", kva, mv, LV, P.get("z_pct", 6.0),
                                     block, sheet, [src(f"CB-{p}", [AL_400_33KV[0] * MV_FEEDER_KM, AL_400_33KV[1] * MV_FEEDER_KM],
                                                        f"estimate: 400 mm2 Al 33 kV, {MV_FEEDER_KM * 1000:g} m")]))
                nodes.append({"id": f"GEN-{p}", "name": f"{mid} {pn} {k} generator", "kind": "generator", "v_nom": LV,
                              "block": block, "sheet": sheet, "rating": {"power_kva": kva, "power_kw": kva * 0.8},
                              "sources": []})
                z, basis = lv_cable(amps_lv, 10)
                nodes.append({"id": f"SWBD-{p}", "name": f"{mid} {pn} {k} LV board", "kind": "switchboard",
                              "v_nom": LV, "block": block, "sheet": sheet, "rating": {"rating_a": round(amps_lv)},
                              "sources": [src(f"TX-{p}", z, basis), src(f"GEN-{p}", z, basis, standby=True)]})
                z, basis = lv_cable(bkw * 1000 / (math.sqrt(3) * LV), 5)
                nodes.append({"id": f"UPS-{p}", "name": f"{mid} {pn} {k} battery inverter", "kind": "ups",
                              "v_nom": LV, "block": block, "sheet": sheet, "rating": {"power_kw": bkw},
                              "sources": [src(f"SWBD-{p}", z, basis)]})
                z, basis = lv_cable(bkw * 1000 / (math.sqrt(3) * LV), 20)
                nodes.append({"id": f"BUS-{p}", "name": f"{mid} {pn} {k} IT busway", "kind": "busbar_section",
                              "v_nom": LV, "block": block, "sheet": sheet, "rating": {"rating_a": round(amps_lv)},
                              "sources": [src(f"UPS-{p}", z, basis)], "z_ohm": [0.000080 * 30, 0.000030 * 30],
                              "z_basis": "estimate: busway, 30 m", "rack_group": mid})
                buses.append(f"BUS-{p}")
            # plant, spread over the module's LV boards
            plant_items = []
            j = 0
            for pl in T.get("plant", []):
                for c in range(1, pl["count"] + 1):
                    board = f"SWBD-{mid}-P{j % P['count'] + 1}"
                    j += 1
                    nid = f"{pl['kind'].upper().replace('_', '-')}-{mid}-{c}"
                    z, basis = lv_cable(pl["elec_kw"] * 1000 / (math.sqrt(3) * LV * 0.9), 40)
                    nodes.append({"id": nid, "name": f"{mid} {pl['label']} {c}", "kind": pl.get("node_kind", pl["kind"]),
                                  "v_nom": LV, "block": block, "sheet": sheet,
                                  "rating": {"power_kw": float(pl["elec_kw"])}, "sources": [src(board, z, basis)],
                                  "plant_kw": float(pl["elec_kw"]),
                                  "plant_basis": f"estimate: {pl['elec_kw']} kW electrical for {pl['duty_kw']} kW duty"})
                    plant_items.append((nid, pl, c))
            # racks: one lumped entry per group of four trains
            groups = [buses[g:g + 4] for g in range(0, len(buses), 4)]
            groups = [g for g in groups if len(g) == 4] or [buses[:4] if len(buses) >= 4 else (buses * 4)[:4]]
            n, R = T["racks"], T["rack"]
            share = [n // len(groups) + (1 if g < n % len(groups) else 0) for g in range(len(groups))]
            for g, (gb, cnt) in enumerate(zip(groups, share)):
                if not cnt:
                    continue
                shelves = R.get("shelves", 8)
                per = shelves // 4
                racks.append({"id": f"{mid}-R{g + 1}", "hall": bid, "block": block, "row": LETTERS[g % 4],
                              "position": g + 1, "x_mm": 0, "y_mm": 0, "front": "N", "su": block, "group": mid,
                              "count": cnt, "max_kw": float(R["max_kw"]), "idle_kw": float(R["idle_kw"]),
                              "shelves": shelves, "psus_per_shelf": R.get("psus_per_shelf", 6),
                              "psu_kw": R.get("psu_kw", 5.5),
                              "feeds": [{"busway": LETTERS[f], "node": gb[f], "feeds": per, "feed_a": 63,
                                         "ups_lineup": LETTERS[f], "shelf_u": []} for f in range(4)],
                              "z_feed_ohm": [RACK_TAPOFF[0] * 5 / 1000, RACK_TAPOFF[1] * 5 / 1000]})
            if T.get("support_kw"):
                support.append({"id": f"{mid}-NET", "hall": bid, "block": block, "row": "N", "position": 1,
                                "type": "N", "title": "network, storage and management", "design_kw": T["support_kw"] * 2,
                                "typical_kw": float(T["support_kw"]), "busways": buses, "group": mid})
            modules_plan.append((mi, mid, mt, T, plant_items))
        plan_buildings.append((b, modules_plan))

    # house generators: shown on the plan and the SLD, not loaded
    H = spec.get("house")
    house = []
    if H:
        for g in range(1, H["groups"] + 1):
            for k in range(1, H["gens_per_group"] + 1):
                nid = f"HOUSE-GEN-{g}{LETTERS[k - 1]}"
                nodes.append({"id": nid, "name": f"House generator group {g} {LETTERS[k - 1]}", "kind": "generator",
                              "v_nom": LV, "block": None, "sheet": "HOUSE",
                              "rating": {"power_kva": float(H["kva"]), "power_kw": H["kva"] * 0.8}, "sources": []})
                house.append(nid)

    graph = {
        "schema": "sd-dc/live-site-graph@1",
        "source": {"spec": spec.get("id"), "note": "Generated by power-sim/tools/build_modular_site.py; do not hand-edit.",
                   "basis": spec.get("basis", "")},
        "estimates": {
            "racks": "racks in a module are lumped: one entry per group of four power trains, `count` racks in lock-step",
            "cables": "33 kV feeders 400 mm2 Al 400 m; LV parallel 240 mm2 Cu per 400 A, 5-40 m",
            "transformers": "impedance from the spec; X/R, no-load and copper loss assumed",
            "plant": "plant shares the mechanical load in proportion to its electrical rating (spec, estimate)",
            "intake": it.get("basis", ""),
        },
        "nodes": nodes, "racks": racks, "support": support,
        "profile": spec.get("profile", {}),
    }
    return graph, plan(spec, plan_buildings, house, racks, support)


# ── the layout ─────────────────────────────────────────────────────────────


def _it(nid, label, kind, x, y, w, h, **kw):
    return {"id": nid, "label": label, "kind": kind, "x": round(x, 2), "y": round(y, 2), "w": round(w, 2),
            "h": round(h, 2), **kw}


def module_area(mi, mid, mt, T, plant_items, x, bay, yn, bh, ys, racks, support):
    """One bay as a column: north yard (plant, half the trains), the hall bay, south yard (the other trains)."""
    ch = []
    P = T["ptu"]
    tt = f"{P.get('label', 'power train')}: transformer, generator and battery"
    north = [p for p in plant_items if p[1].get("where", "north") == "north"]
    roof = [p for p in plant_items if p[1].get("where") == "roof"]
    m = 0.6
    # north yard: plant rows from the top, then trains
    cols = 2
    w = (bay - 3 * m) / cols
    y = 1.0
    for i, (nid, pl, c) in enumerate(north):
        ch.append(_it(nid, f"{pl.get('short', pl['label'])} {c}", pl.get("node_kind", pl["kind"]),
                      m + (i % cols) * (w + m), y + (i // cols) * 11.0, w, 10.0, asset=nid))
    y += math.ceil(len(north) / cols) * 11.0 + 2.0
    half = math.ceil(P["count"] / 2)
    trains = [f"{mid}-P{k}" for k in range(1, P["count"] + 1)]
    tn, ts = trains[:half], trains[half:]
    ph = max(4.0, (yn - y - 1.0) / max(1, math.ceil(len(tn) / cols)) - m)
    for i, p in enumerate(tn):
        ch.append(_it(f"UPS-{p}", p.rsplit("-", 1)[1], "ups", m + (i % cols) * (w + m), y + (i // cols) * (ph + m),
                      w, ph, asset=f"UPS-{p}", title=tt))
    # hall bay
    hy = yn
    rk = [r for r in racks if r["group"] == mid]
    rh = (bh - 4.0 - (len(roof) and 5.0)) / max(1, len(rk)) - m
    for i, r in enumerate(rk):
        ch.append(_it(r["id"], f"{r['count']} racks", "rack", m, hy + 2.0 + i * (rh + m), bay - 2 * m - 3.0, rh,
                      rack=r["id"], title=f"{r['count']} racks fed A-D from " + ", ".join(f["node"].rsplit("-", 1)[1] for f in r["feeds"])))
    for s in support:
        if s["group"] == mid:
            ch.append(_it(s["id"], "NET", "support", bay - m - 2.6, hy + 2.0, 2.6, 6.0, title=s["title"]))
    rw = (bay - (len(roof) + 1) * 0.3) / max(1, len(roof))
    for i, (nid, pl, c) in enumerate(roof):
        ch.append(_it(nid, f"{pl.get('short', 'CH')}{c}", pl.get("node_kind", pl["kind"]), 0.3 + i * (rw + 0.3),
                      hy + bh - 4.6, rw, 4.0, asset=nid, title="on the roof"))
    # south yard
    sy = yn + bh + 1.5
    ph = max(4.0, (ys - 2.5) / max(1, math.ceil(len(ts) / cols)) - m)
    for i, p in enumerate(ts):
        ch.append(_it(f"UPS-{p}", p.rsplit("-", 1)[1], "ups", m + (i % cols) * (w + m), sy + (i // cols) * (ph + m),
                      w, ph, asset=f"UPS-{p}", title=tt))
    return {"id": mid, "label": f"M{mi:02d} · {T.get('short', mt)}", "kind": "area", "x": round(x, 2), "y": 0,
            "w": bay, "h": round(yn + bh + ys, 2), "children": ch,
            "note": f"{T['label']}: {T['racks']} racks, {P['count']} {P.get('plural', 'power trains')} ({P.get('spare', 0)} spare). "
                    "North yard: dry coolers and trains; hall bay; roof chillers; south yard: trains."}


def plan(spec, plan_buildings, house, racks, support) -> dict:
    S = spec["site"]
    kids = []
    for b, mods in plan_buildings:
        bay, end = float(b["bay_m"]), float(b.get("end_bay_m", 0))
        yn, ys, bh = float(b.get("yard_north_m", 0)), float(b.get("yard_south_m", 0)), float(b["h"])
        x0 = end if b.get("end_bay", "east") == "west" else 0.0
        ch = [module_area(mi, mid, mt, T, pi, x0 + (mi - 1) * bay, bay, yn, bh, ys, racks, support)
              for mi, mid, mt, T, pi in mods]
        if end:
            ex = 0.0 if b.get("end_bay", "east") == "west" else len(mods) * bay
            ch.append({"id": f"{b['id']}-END", "label": "End bay", "kind": "area", "x": ex, "y": yn, "w": end, "h": bh,
                       "children": [], "note": "Plant, loading dock and support rooms (not modelled)."})
        kids.append({"id": b["id"], "label": b.get("label", b["id"]), "kind": "area", "x": b["x"], "y": b["y"] - yn,
                     "w": float(b["w"]), "h": round(yn + bh + ys, 2), "children": ch,
                     "note": "Hall in the middle; the yards north and south of it are drawn as part of each bay."})
    sub = S["substation"]
    secs = spec["intake"]["sections"]
    lines = spec["intake"].get("lines") or secs
    sw = (sub["w"] - 2.0) / len(secs)
    ich = []
    for i, s in enumerate(secs):
        ln = lines[i % len(lines)]
        first = [(f"GRID-{ln}", "utility_supply", f"Line {ln}")] if (i < len(lines) or lines is secs) else \
            [(f"GRID-{ln}#{s}", "area", "")]
        split = bool(spec["intake"].get("split_secondary")) and len(secs) > 1
        rows = first + [(f"TX-HV-{s}1" if split else f"TX-HV-{s}", "transformer", f"TX {s}"),
                        [(f"MV-SWBD-{s}{w}", "switchboard", f"MV {s}{w}") for w in (1, 2)] if split
                        else (f"MV-SWBD-{s}", "switchboard", f"MV {s}")]
        rh = (sub["h"] - 6.0) / 3
        for j, row in enumerate(rows):
            items = row if isinstance(row, list) else [row]
            iw = (sw - 1.0) / len(items)
            for k, (nid, kind, lab) in enumerate(items):
                if kind == "area":
                    continue
                ich.append(_it(nid, lab, kind, 1.0 + i * sw + 0.5 + k * iw, 3.0 + j * rh, iw - (0.5 if len(items) > 1 else 0),
                               rh - 1.5, asset=nid))
    kids.append({"id": "INTAKE", "label": "Substation", "kind": "area", **{k: sub[k] for k in ("x", "y", "w", "h")},
                 "children": ich, "note": spec["intake"].get("basis", "")})
    if house:
        hz = S.get("house", {"x": sub["x"], "y": sub["y"] + sub["h"] + 4, "w": sub["w"], "h": 14})
        hw = (hz["w"] - 1.0) / len(house)
        kids.append({"id": "HOUSE", "label": "House generators", "kind": "area", **{k: hz[k] for k in ("x", "y", "w", "h")},
                     "children": [_it(n, n.removeprefix("HOUSE-GEN-"), "generator", 0.5 + i * hw, 3.0, hw - 0.5, hz["h"] - 4.0,
                                      asset=n) for i, n in enumerate(house)],
                     "note": "Site services generators. Location assumed: not identified on the site plan."})
    for a in S.get("areas", []):
        kids.append({"id": a["id"], "label": a["label"], "kind": "area", **{k: a[k] for k in ("x", "y", "w", "h")},
                     "children": [], "note": a.get("note", "")})
    root = {"id": "SITE", "label": spec.get("title", "Site"), "kind": "area", "x": 0, "y": 0, "w": S["w"], "h": S["h"],
            "children": kids}
    return {"schema": "dtpower/plan@1", "basis": spec.get("plan_basis", "Schematic: buildings and yards at the site "
            "plan's positions, equipment within each bay arranged, not surveyed."), "source": {"spec": spec.get("id")},
            "root": root}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    g, p = build(json.loads(Path(a.spec).read_text()))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(g, separators=(",", ":")))
    out.with_name(out.stem + ".plan.json").write_text(json.dumps(p, separators=(",", ":")) + "\n")
    kinds: dict = {}
    for n in g["nodes"]:
        kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
    print(f"{out}: {len(g['nodes'])} assets {kinds}, {len(g['racks'])} rack entries "
          f"({sum(r['count'] for r in g['racks'])} racks), {len(g['support'])} support")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
