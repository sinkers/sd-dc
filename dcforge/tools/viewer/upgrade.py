"""Fill the sd-dc/rack-layout@0.2 fields (TOOLKIT.md section 4) that a layout does not carry yet.

Stream B's bridge while stream A builds the real 0.2 generator: every field that is already present is left
alone, so A's output passes through untouched and this becomes a no-op. Whatever it does fill is listed in
layout["fixture"]["fields"] and the viewer marks the page as carrying derived (fixture) values.

Pure Python and the standard library only, so the builder page can run it in Pyodide after generate().
"""
import json
import math
from collections import Counter, OrderedDict

RACK_W, RACK_D = 600, 1200
BLANKS = {
    "blank-1u": {"id": "blank-1u", "category": "it.passive.blank", "vendor": "generic", "model": "Blanking panel, 1U",
                 "ru": 1, "weight_kg": 0.5, "power": {"nameplate_kw": 0}, "confidence": "allowance", "public": True,
                 "sources": [{"key": "fixture", "title": "viewer fixture allowance", "public": True}]},
    "blank-2u": {"id": "blank-2u", "category": "it.passive.blank", "vendor": "generic", "model": "Blanking panel, 2U",
                 "ru": 2, "weight_kg": 0.9, "power": {"nameplate_kw": 0}, "confidence": "allowance", "public": True,
                 "sources": [{"key": "fixture", "title": "viewer fixture allowance", "public": True}]},
}
FACILITY_DEFAULTS = {
    "critical_other_kw": 45.0, "critical_other_factor": 0.67, "growth": 0.10, "peak": 1.05, "ups_loss": 0.25,
    "lighting_kw_per_m2": 0.00968, "liquid_factor": 0.08, "air_factor": 0.10, "service_factor": 1.25,
    "voltage_v": 400, "gen_ws_factor": 1.3, "gen_cool_factor": 1.5, "distribution_factor": 1.125,
}


def _r(x, n=3):
    return None if x is None else round(x, n)


def member_ranges(ids):
    """['C01'..'C10','C12'] -> 'C01-C10, C12'."""
    out, run = [], []

    def split(i):
        p = i.rstrip("0123456789")
        return p, (int(i[len(p):]) if i[len(p):] else None), len(i) - len(p)

    def flush():
        if run:
            out.append(run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}")
    for i in ids:
        if run:
            p0, n0, w0 = split(run[-1])
            p1, n1, w1 = split(i)
            if p0 == p1 and n0 is not None and n1 == n0 + 1:
                run.append(i)
                continue
            flush()
        run = [i]
    flush()
    return ", ".join(out)


def equipment_power(e, rack, dist_factor):
    """Per-item power block (TOOLKIT section 4)."""
    p = e.get("power") or {}
    el = e.get("electrical") or {}
    cat = e.get("category", "")
    name = float(p.get("nameplate_kw") or 0)
    mx = el.get("max_system_w")
    mx = mx / 1000 if mx else None
    pb = str(p.get("basis") or "").lower()
    if mx is None and name and "max" in pb and "not published" not in pb and "max not" not in pb:
        mx = name  # the catalogue nameplate is itself the published maximum (e.g. "14.3 kW max")
    typ = p.get("typical_kw")
    if typ is None and el.get("typical_system_w"):
        typ = el["typical_system_w"] / 1000
    basis = {"nameplate_kw": "published" if e.get("confidence") == "published" else
             f"{e.get('confidence', 'estimate')}: {p.get('basis', 'catalogue nameplate')}"}
    if mx is not None and name:
        der = max(0.0, 1 - mx / name)
        basis["derating"] = "derived: 1 - max demand / nameplate"
        basis["max_demand_kw"] = "published"
    else:
        der = float(rack.get("derating") or 0)
        basis["derating"] = "estimate: rack derating from the architecture or project"
        basis["max_demand_kw"] = "not published"
    design = name * (1 - der)
    lf = (e.get("cooling") or {}).get("liquid_fraction")
    if lf is None:
        lf = float(rack.get("dlc_capture") or 0) if cat.startswith("it.gpu") else 0.0
        basis["to_liquid_kw"] = "estimate: rack DLC capture applied to GPU items"
    return {"nameplate_kw": _r(name), "max_demand_kw": _r(mx), "typical_kw": _r(typ), "derating": _r(der, 4),
            "design_kw": _r(design), "distribution_kw": _r(name * dist_factor),
            "to_liquid_kw": _r(design * lf), "to_air_kw": _r(design * (1 - lf)), "basis": basis}


def sum_power(blocks):
    keys = ("nameplate_kw", "design_kw", "distribution_kw", "to_liquid_kw", "to_air_kw", "typical_kw")
    t = {k: _r(sum(b.get(k) or 0 for b in blocks)) for k in keys}
    known = [b["max_demand_kw"] for b in blocks if b.get("max_demand_kw") is not None]
    t["max_demand_kw"] = _r(sum(known)) if known else None
    t["max_demand_partial"] = bool(known) and len(known) < sum(1 for b in blocks if b.get("nameplate_kw"))
    t["derating"] = _r(1 - t["design_kw"] / t["nameplate_kw"], 4) if t["nameplate_kw"] else 0
    return t


def upgrade(layout, hall_req=None, facility_req=None):
    L = layout
    filled = []
    eq = L.setdefault("equipment", {})
    fac_in = dict(FACILITY_DEFAULTS, **(facility_req or {}))
    dist = fac_in["distribution_factor"]
    dev = {d["id"]: d for d in L.get("devices", [])}

    # blanks: every free U carries a blanking panel
    if not any(s.get("role") == "blank" for r in L["racks"] for s in r["slots"]):
        filled.append("racks[].slots[] blanks")
        for r in L["racks"]:
            occ = set()
            for s in r["slots"]:
                occ.update(range(s["u"], s["u"] + s["ru"]))
            free = [u for u in range(1, r["rack_u"] + 1) if u not in occ]
            runs, run = [], []
            for u in free:
                if run and u != run[-1] + 1:
                    runs.append(run)
                    run = []
                run.append(u)
            if run:
                runs.append(run)
            for run in runs:
                u = run[0]
                left = len(run)
                while left:
                    ru = 2 if left >= 2 else 1
                    r["slots"].append({"u": u, "ru": ru, "equipment": f"blank-{ru}u", "role": "blank"})
                    u += ru
                    left -= ru
            r["slots"].sort(key=lambda s: -s["u"])
            r.setdefault("totals", {})["u_blanked"] = sum(len(x) for x in runs)
        for k, v in BLANKS.items():
            eq.setdefault(k, v)
        bom = {b["equipment"]: b for b in L.get("bom", [])}
        for k in BLANKS:
            n = sum(1 for r in L["racks"] for s in r["slots"] if s["equipment"] == k)
            if n and k not in bom:
                L.setdefault("bom", []).append({"equipment": k, "qty": n, "category": "it.passive.blank",
                                                "vendor": "generic", "model": BLANKS[k]["model"]})
    for k in BLANKS:
        if any(s["equipment"] == k for r in L["racks"] for s in r["slots"]):
            eq.setdefault(k, BLANKS[k])

    # power per device and per rack
    rack_by = {r["id"]: r for r in L["racks"]}
    if not all("power" in d for d in L.get("devices", [])):
        filled.append("devices[].power")
        for d in L.get("devices", []):
            d.setdefault("power", equipment_power(eq.get(d["equipment"], {}), rack_by.get(d.get("rack"), {}), dist))
    if not all("max_demand_kw" in r.get("totals", {}) for r in L["racks"]):
        filled.append("racks[].totals power")
        for r in L["racks"]:
            blocks = [equipment_power(eq.get(s["equipment"], {}), r, dist) for s in r["slots"]]
            t = r.setdefault("totals", {})
            for k, v in sum_power(blocks).items():
                t[k] = v
            t["limit_kw"] = r.get("power_limit_kw")
            t["weight_kg"] = _r(sum(float(eq.get(s["equipment"], {}).get("weight_kg") or 0) for s in r["slots"]), 2)

    # rack types: racks with an identical slot signature share one
    if not L.get("rack_types"):
        filled.append("rack_types, racks[].type")
        sig_of = OrderedDict()
        for r in L["racks"]:
            sig = (tuple((s["u"], s["ru"], s["equipment"]) for s in r["slots"] if s.get("role") != "blank"),
                   tuple(sorted(z["equipment"] for z in r.get("zero_u", []))), r.get("power_limit_kw"),
                   r.get("dlc_capture"), r.get("rack_u"))
            sig_of.setdefault((r.get("template") or r["id"][0], sig), []).append(r)
        per_tpl = Counter(t for t, _ in sig_of)
        seen = Counter()
        types = []
        for (tpl, _), rs in sig_of.items():
            seen[tpl] += 1
            tid = tpl if per_tpl[tpl] == 1 else f"{tpl}{seen[tpl]}"
            for r in rs:
                r["type"] = tid
            rep = rs[0]
            types.append({"id": tid, "title": rep.get("title", tid), "members": [r["id"] for r in rs],
                          "member_ranges": member_ranges([r["id"] for r in rs]), "qty": len(rs),
                          "rack_u": rep["rack_u"], "power_limit_kw": rep.get("power_limit_kw"),
                          "dlc_capture": rep.get("dlc_capture"), "slots": rep["slots"],
                          "zero_u": rep.get("zero_u", []), "totals": dict(rep["totals"]),
                          "totals_all": {k: _r((rep["totals"].get(k) or 0) * len(rs))
                                         for k in ("nameplate_kw", "design_kw", "distribution_kw",
                                                   "to_liquid_kw", "to_air_kw", "weight_kg")}})
        L["rack_types"] = types

    # hall and positions
    if "hall" not in L or not all("position" in r for r in L["racks"]):
        filled.append("hall, racks[].position")
        h = dict(hall_req or {})
        n = len(L["racks"])
        rpr = h.get("racks_per_row") or max(2, min(12, math.ceil(n / max(1, math.ceil(n / 12)))))
        if n > 4 and rpr >= n:
            rpr = math.ceil(n / 2)
        cont = h.get("containment", "hac")
        rw, rd = h.get("rack_w_mm", RACK_W), h.get("rack_d_mm", RACK_D)
        ca, ha = h.get("cold_aisle_mm", 1200), h.get("hot_aisle_mm", 1200)
        end = 1800
        liquid = any((r.get("dlc_capture") or 0) > 0 for r in L["racks"])
        rows_r = [L["racks"][i:i + rpr] for i in range(0, n, rpr)]
        rows, aisles, cdus = [], [], []
        y = 0
        aisles.append({"id": "CA1", "kind": "cold", "x0": 0, "y0": 0, "x1": end * 2 + rpr * rw, "y1": ca,
                       "contained": cont == "cac"})
        y = ca
        nca, nha = 1, 0
        W = end * 2 + rpr * rw
        for i, rr in enumerate(rows_r):
            rid = chr(ord("A") + i)
            front = "N" if i % 2 == 0 else "S"
            rows.append({"id": rid, "racks": [r["id"] for r in rr], "front": front, "aisle_front": "cold",
                         "y_mm": y})
            for j, r in enumerate(rr):
                r["position"] = {"row": rid, "index": j + 1, "x_mm": end + j * rw, "y_mm": y,
                                 "rot_deg": 0 if front == "N" else 180, "front": front, "w_mm": rw, "d_mm": rd}
            y += rd
            if front == "N":
                nha += 1
                x1 = end + len(rr) * rw
                aisles.append({"id": f"HA{nha}", "kind": "hot", "x0": end, "y0": y, "x1": end + rpr * rw,
                               "y1": y + ha, "contained": cont == "hac"})
                if liquid:
                    cdus.append({"id": f"CDU-{nha}", "x_mm": end - 1000, "y_mm": y - rd + 100, "w_mm": 600,
                                 "d_mm": 1200})
                y += ha
            else:
                nca += 1
                aisles.append({"id": f"CA{nca}", "kind": "cold", "x0": 0, "y0": y, "x1": W, "y1": y + ca,
                               "contained": cont == "cac"})
                y += ca
        L["hall"] = {"containment": cont, "rows": rows, "aisles": aisles, "cdus": cdus,
                     "extent_mm": {"w": W, "d": y}, "racks_per_row": rpr, "rack_w_mm": rw, "rack_d_mm": rd}

    # cable lengths from positions
    if any(c.get("length_m") is None for c in L.get("cables", [])):
        filled.append("cables[].length_m")
        pos = {r["id"]: r["position"] for r in L["racks"]}
        for c in L["cables"]:
            if c.get("length_m") is not None:
                continue
            da, db = dev.get(c["a"]), dev.get(c["b"])
            if not da or not db or da.get("rack") not in pos or db.get("rack") not in pos:
                continue
            pa, pb = pos[da["rack"]], pos[db["rack"]]
            ua, ub = (da.get("u") or 24) * 0.04445, (db.get("u") or 24) * 0.04445
            if da["rack"] == db["rack"]:
                m = abs(ua - ub) + 1.0
            else:
                horiz = (abs(pa["x_mm"] - pb["x_mm"]) + abs(pa["y_mm"] - pb["y_mm"])) / 1000
                m = horiz + (2.6 - ua) + (2.6 - ub) + 1.0
            c["length_m"] = math.ceil(m * 1.1 * 2) / 2

    # per-device connection summary
    if not all("connections_summary" in d for d in L.get("devices", [])):
        if not any("connections_summary" in d for d in L.get("devices", [])):
            filled.append("devices[].connections_summary")
        cs = {}
        for c in L.get("cables", []):
            for e in (c["a"], c["b"]):
                cs.setdefault(e, Counter())[c.get("fabric") or c.get("kind")] += 1
        for d in L.get("devices", []):
            d["connections_summary"] = dict(cs.get(d["id"], {}))

    # totals and facility (CDCDP, as a rack-layout workbook's Facility Requirements sheet)
    t = L.setdefault("totals", {})
    if "max_demand_kw" not in t:
        filled.append("totals power")
        for k, v in sum_power([r["totals"] for r in L["racks"]]).items():
            if k != "max_demand_partial":
                t[k] = v
        t["max_demand_partial"] = any(r["totals"].get("max_demand_partial") or r["totals"].get("max_demand_kw") is None
                                      for r in L["racks"] if r["totals"].get("nameplate_kw"))
        t["weight_kg"] = _r(sum(r["totals"].get("weight_kg") or 0 for r in L["racks"]), 1)
    if "facility" not in L:
        filled.append("facility")
        f = fac_in
        it = t["design_kw"]
        crit = f["critical_other_kw"] * f["critical_other_factor"]
        grow = it * f["growth"]
        peak = (it + crit + grow) * f["peak"]
        ups = (it + crit + grow) * f["ups_loss"]
        ext = L["hall"]["extent_mm"]
        area = round(ext["w"] * ext["d"] / 1e6 * 1.3)
        light = area * f["lighting_kw_per_m2"]
        tot7 = peak + ups + light
        liq = t["to_liquid_kw"] * f["liquid_factor"]
        air = t["to_air_kw"] * f["air_factor"]
        cool = liq + air
        fac = tot7 + cool
        svc = fac * f["service_factor"]
        amps = svc * 1000 / (f["voltage_v"] * 1.73)
        g13, g14 = tot7 * f["gen_ws_factor"], cool * f["gen_cool_factor"]
        lines = [
            ("#1", "Certified IT load-sizing", "sum of rack design loads", None, it),
            ("2", "Critical load not in the sizing", f"input x {f['critical_other_factor']}", f["critical_other_kw"], crit),
            ("3", "Future loads", "#1 x growth", f["growth"], grow),
            ("4", "Peak power draw", f"(#1 + #2 + #3) x {f['peak']}", None, peak),
            ("5", "UPS inefficiency and battery charging", f"(#1 + #2 + #3) x {f['ups_loss']}", f["ups_loss"], ups),
            ("6", "Lighting (LED)", f"m2 x {f['lighting_kw_per_m2']}", area, light),
            ("7", "Total power to support electrical", "#4 + #5 + #6", None, tot7),
            ("8a", "Liquid loop plant", "heat to liquid x factor", f["liquid_factor"], liq),
            ("8b", "Air loop plant", "heat to air x factor", f["air_factor"], air),
            ("8", "Total power to support cooling", "#8a + #8b", None, cool),
            ("9", "Total facility power", "#7 + #8", None, fac),
            ("10", "Requirement to national regulations", f"#9 x {f['service_factor']}", None, svc),
            ("12", "Electrical service required (A)", f"(#10 x 1000) / ({f['voltage_v']} V x 1.73)", f["voltage_v"], amps),
            ("13", "Whitespace load requiring generator", f"#7 x {f['gen_ws_factor']}", None, g13),
            ("14", "Cooling load requiring generator", f"#8 x {f['gen_cool_factor']}", None, g14),
            ("15", "Size of generator", "#13 + #14", None, g13 + g14),
        ]
        L["facility"] = {
            "method": "CDCDP", "factors": f,
            "lines": [dict({"n": "#" + n.lstrip("#"), "item": i, "calc": c, "input": inp},
                           **({"a": _r(v, 0)} if n == "12" else {"kw": _r(v, 2)})) for n, i, c, inp, v in lines],
            "it_design_kw": _r(it), "it_nameplate_kw": t["nameplate_kw"], "critical_other_kw": _r(crit),
            "growth_kw": _r(grow), "peak_kw": _r(peak), "ups_losses_kw": _r(ups), "lighting_kw": _r(light),
            "cooling_liquid_kw": _r(liq), "cooling_air_kw": _r(air), "facility_kw": _r(fac), "service_kva": _r(svc),
            "service_a": _r(amps, 0), "generator_kw": _r(g13 + g14), "pue_indicative": _r((it + cool) / it, 3) if it else None,
            "heat_to_liquid_kw": t["to_liquid_kw"], "heat_to_air_kw": t["to_air_kw"], "floor_area_m2": area,
        }

    if filled:
        prev = L.get("fixture") or {"by": "tools/viewer/upgrade.py", "fields": []}
        prev["fields"] = sorted(set(prev["fields"]) | set(filled))
        L["fixture"] = prev
    return L


if __name__ == "__main__":
    import sys
    lay = json.load(open(sys.argv[1]))
    json.dump(upgrade(lay), open(sys.argv[2], "w") if len(sys.argv) > 2 else sys.stdout, indent=1, default=str)
