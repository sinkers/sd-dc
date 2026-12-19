"""Thermal link: air inputs, input hash, CFD/twin run status and air-load placement (TOOLKIT.md section 12).

Stream H. Stdlib only, no I/O, so it runs beside core.py and cabling.py in Pyodide. The CLIs that touch disk are
`tools/to_cfd.py` (writes the CFD case and the digital-twin hall preset) and `tools/thermal.py` (runs the twin,
registers CFD results, attaches the status, runs the placement pass).

What it does:

* `air_inputs(layout, config)`: the air-relevant inputs of a layout (rack footprints and positions, per-rack heat to
  air and airflow with basis, containment, cooler layout, supply temperature, design rise). `input_hash()` hashes
  exactly that, so a CFD or twin run is matched to the layout it was run for and goes stale when any of it changes.
* `zonal_steady(pod, ...)`: the steady state of the sd-dc digital twin's hall model (`digital-twin/rom/dthall`:
  gap.py closure, rackfan.py flows, model.py balances), solved algebraically instead of by time integration, in pure
  Python. Same node graph (fan wall modules at the two pod ends -> four cold zones, row x west/east half -> racks ->
  hot aisle -> return) and the same calibrated coefficients, so it reproduces the twin's steady answer (checked by
  `tools/thermal.py twin --compare`) at ~1/1000 of the cost. It is the fast evaluator for the placement search; the
  twin itself scores the before/after.
* `attach(layout, runs, config)`: the layout's `thermal` block (status not-run | twin-estimate | cfd-run | stale).
* `place(layout, options)`: placement pass. Racks are permuted over the existing slots (cabling.py's slots and
  constraints), minimising (lexicographic) cable links over reach, then rack-scenario pairs whose peak inlet exceeds
  the configured limit, then w_cable x cable energy / start + w_air x air cost / start.

Inlet limits are referred to by class name; the numbers are whatever the user configured (`data/thermal.yaml`,
`DEFAULTS["classes"]`). The defaults are labelled user-configurable and are not quoted from ASHRAE text.
"""

import hashlib
import json
import math
import random

SCHEMA = "sd-dc/thermal@0.1"
CP = 1005.0  # J/(kg K), same as dthall.constants and the CFD dictionary generators
R_AIR = 287.05
P_ATM = 101325.0
KELVIN = 273.15
M3S_TO_CFM = 2118.88

DEFAULTS = {
    "supply_temp_c": 24.0,
    "supply_temp_basis": "user-configurable default (request thermal.supply_temp_c or data/thermal.yaml)",
    "design_delta_t_k": 15.0,
    "design_delta_t_basis": "server air temperature rise used for airflow where a device publishes none; the "
                            "value the sd-dc CFD cases and twin use (hallParameters serverDeltaT_K)",
    "inlet_class": "A2",
    "limit_basis": "allowable",
    "classes": {
        "_note": "User-configurable inlet limits by class name. Defaults copied from the sd-dc case-hall "
                 "hallParameters comment and the twin's hall.json; set them from your own licensed copy of the "
                 "thermal guidelines. Not quoted from ASHRAE text.",
        "A1": {"recommended_max_c": 27.0, "allowable_max_c": 32.0},
        "A2": {"recommended_max_c": 27.0, "allowable_max_c": 35.0},
        "A3": {"recommended_max_c": 27.0, "allowable_max_c": 40.0},
        "A4": {"recommended_max_c": 27.0, "allowable_max_c": 45.0},
    },
    "use_device_inlet_max": True,
    "hot_margin_k": 2.0,
    "cooling": {
        "kind": "fanwall",
        "module": {"name": "fan wall module, FWCV 40L1 class", "capacity_kw": 237.5, "airflow_m3h": 62500.0,
                   "w_mm": 4000.0, "d_mm": 1600.0, "h_mm": 2000.0,
                   "basis": "per-module rating in sd-dc cfd-cabinet-cooling case-hall/system/hallParameters "
                            "(Schneider Uniflair FWCV 40L1: 237.5 kW net sensible, 62,500 m3/h, at RAT 37 C)"},
        "modules_stacked": 2,
        "redundancy": 1,
        "clearance_mm": 4000.0,
        "rear_gap_mm": 1600.0,
        "duty_margin": 0.10,
        "duty_basis": "fan walls run at the modelled rack draw + duty_margin with all modules on (typical "
                      "practice: supply/demand ~1.04-1.10); survivors ramp to nameplate on a module loss",
    },
    "room": {"eave_mm": 4600.0, "apex_mm": 5200.0, "plenum_floor_mm": 4000.0, "rack_h_mm": None,
             "basis": "assumed hall height and plenum deck (deck at 4.0 m); set per project"},
    "calibration": "case-hall",
    "calibrations": {
        "case-hall": {
            "source": "sd-dc digital-twin rom/dthall/params_calibrated.json (fit to cfd-cabinet-cooling case-hall: "
                      "contained hot aisle, ceiling plenum, 24 x 36 kW, 0.21 K gate)",
            "supply_reach": 0.72, "zone_coupling": 0.5, "module_flow_multiplier": 1.0415881795562207,
            "fan_flow_multiplier": 1.2627324935252697, "fan_flow_floor": 0.25,
            "recirc_baseline": {"end": 0.13696909657712297, "next": 0.03855707917884238,
                                "mid": 0.02020500478332823},
            "recirc_gain": 0.6304402584147655, "recirc_exponent": 0.6341748228045795,
            "max_recirc_fraction": 0.95, "peak_multiplier": 6.275373775298131},
    },
    "placement": {"enabled": True, "w_air": 1.0, "w_cable": 1.0, "iters": None, "seed": 1,
                  "n1": True, "air_cost": "kW-weighted peak inlet rise over supply, design + worst single fan wall module off (K)"},
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def config_from(options=None):
    """DEFAULTS merged with data/thermal.yaml (as a dict) and request.thermal overrides."""
    return _merge(DEFAULTS, options or {})


def density(t_k):
    return P_ATM / (R_AIR * t_k)


# ------------------------------------------------------------------------------------------------- air inputs

def _rack_airflow(layout, rack_id, air_kw, dt_k, t_sup_k):
    """Rack airflow (m3/s) from device data: a device's published airflow where it has one, else its heat to air
    at the design rise. Returns (m3s, basis)."""
    eq = layout.get("equipment") or {}
    rho = density(t_sup_k)
    tot, pub, der = 0.0, [], []
    for d in layout.get("devices") or []:
        if d.get("rack") != rack_id:
            continue
        p = d.get("power") or {}
        a_kw = float(p.get("to_air_kw") or 0.0)
        if a_kw <= 0 and not d.get("system"):
            continue
        e = eq.get(d.get("equipment")) or {}
        cfm = ((e.get("thermal") or {}).get("airflow_cfm") or {})
        cfm_max = cfm.get("max") if isinstance(cfm, dict) else None
        if cfm_max:
            tot += float(cfm_max) / M3S_TO_CFM
            pub.append(d["equipment"])
        elif a_kw > 0:
            tot += a_kw * 1000.0 / (rho * CP * dt_k)
            der.append(d["equipment"])
    if tot <= 0 and air_kw > 0:
        tot = air_kw * 1000.0 / (rho * CP * dt_k)
        der.append("rack total")
    basis = []
    if pub:
        basis.append("published max airflow: " + ", ".join(sorted(set(pub))))
    if der:
        basis.append(f"derived: heat to air / (rho cp x {dt_k:g} K): " + ", ".join(sorted(set(der))))
    return tot, "; ".join(basis) or "no air load"


def _rack_inlet_max(layout, rack_id):
    """Lowest published maximum inlet temperature of the air-cooled devices in a rack (vendor spec), or None."""
    eq = layout.get("equipment") or {}
    best, who = None, None
    for d in layout.get("devices") or []:
        if d.get("rack") != rack_id or not float((d.get("power") or {}).get("to_air_kw") or 0):
            continue
        t = ((eq.get(d.get("equipment")) or {}).get("thermal") or {}).get("inlet_c") or {}
        mx = t.get("max") if isinstance(t, dict) else None
        if mx is not None and (best is None or mx < best):
            best, who = float(mx), d["equipment"]
    return best, who


def pods(layout):
    """Pods = pairs of rows facing one hot aisle (the unit both the twin and the CFD case model). Twin row 'A' is
    the row at lower y. Each pod: {id, aisle, rows {A: row id, B: row id}, columns [x_mm], slots {(A|B, pos): rack}}.
    Rows not paired by a hot aisle are returned in `unpaired`."""
    h = layout["hall"]
    rows = {r["id"]: r for r in h["rows"]}
    racks = {r["id"]: r for r in layout["racks"]}
    out, used = [], set()
    for a in h.get("aisles") or []:
        if a.get("kind") != "hot" or len(a.get("rows") or []) != 2:
            continue
        r1, r2 = sorted(a["rows"], key=lambda rid: rows[rid]["y0"])
        used.update((r1, r2))
        xs = sorted({racks[k]["position"]["x_mm"] for rid in (r1, r2) for k in rows[rid]["racks"]})
        col = {x: i for i, x in enumerate(xs)}
        slots = {}
        for tag, rid in (("A", r1), ("B", r2)):
            for k in rows[rid]["racks"]:
                slots[(tag, col[racks[k]["position"]["x_mm"]])] = k
        out.append({"id": f"pod{len(out) + 1}", "aisle": a["id"], "contained": bool(a.get("contained")),
                    "rows": {"A": r1, "B": r2}, "columns": xs, "slots": slots,
                    "aisle_geom": {k: a[k] for k in ("x0", "y0", "x1", "y1")}})
    unpaired = [rid for rid in rows if rid not in used]
    return out, unpaired


def cooler_plan(air_kw, cfg, hall_depth_mm):
    """Fan wall modules for one pod: N = ceil(air / module capacity), + redundancy, split over two ends, stacked
    `modules_stacked` high, so units per end = modules per end / stacked."""
    c = cfg["cooling"]
    m = c["module"]
    n = max(1, int(math.ceil(air_kw / m["capacity_kw"] - 1e-9)))
    total = n + int(c.get("redundancy") or 0)
    st = int(c.get("modules_stacked") or 1)
    per_end = int(math.ceil(total / 2.0 / st)) * st
    units = per_end // st
    width = units * m["w_mm"]
    return {"kind": c["kind"], "ends": ["west", "east"], "modules_per_end": per_end, "units_per_end": units,
            "modules_stacked": st, "module": dict(m), "modules_total": 2 * per_end,
            "capacity_kw_total": round(2 * per_end * m["capacity_kw"], 1),
            "capacity_kw_n_minus_1": round((2 * per_end - 1) * m["capacity_kw"], 1),
            "airflow_m3h_total": round(2 * per_end * m["airflow_m3h"], 0),
            "needed_n": n, "redundancy": f"N+{2 * per_end - n}",
            "fits_hall_depth": width <= hall_depth_mm, "bank_width_mm": width,
            "basis": f"{n} modules carry {air_kw:.1f} kW to air at {m['capacity_kw']:g} kW each; + "
                     f"{c.get('redundancy')} redundant, rounded to {st}-high units at both pod ends"}


def air_inputs(layout, cfg=None):
    """The canonical air-relevant inputs: what the hash covers and what the CFD case and twin preset are built from."""
    cfg = cfg or config_from()
    t_sup = float(cfg["supply_temp_c"])
    dt = float(cfg["design_delta_t_k"])
    h = layout["hall"]
    racks = []
    for r in sorted(layout["racks"], key=lambda r: r["id"]):
        p = r["position"]
        air = float((r.get("totals") or {}).get("to_air_kw") or 0.0)
        q, basis = _rack_airflow(layout, r["id"], air, dt, t_sup + KELVIN)
        racks.append({"id": r["id"], "row": p["row"], "index": p["index"], "x_mm": p["x_mm"], "y_mm": p["y_mm"],
                      "w_mm": p["w_mm"], "d_mm": p["d_mm"], "rot_deg": p["rot_deg"], "front": p["front"],
                      "rack_u": r.get("rack_u"), "air_kw": round(air, 3),
                      "liquid_kw": round(float((r.get("totals") or {}).get("to_liquid_kw") or 0.0), 3),
                      "airflow_m3s": round(q, 4), "airflow_cfm": round(q * M3S_TO_CFM, 0), "airflow_basis": basis})
    pl, unpaired = pods(layout)
    coolers = []
    for pod in pl:
        rows = set(pod["rows"].values())
        air = sum(x["air_kw"] for x in racks if x["row"] in rows)
        coolers.append(dict(cooler_plan(air, cfg, h["extent_mm"]["d"]), pod=pod["id"]))
    return {
        "racks": racks,
        "containment": {"kind": h.get("containment"),
                        "aisles": [{k: a.get(k) for k in ("id", "kind", "x0", "y0", "x1", "y1", "contained", "rows")}
                                   for a in h.get("aisles") or []]},
        "pods": [{"id": p["id"], "aisle": p["aisle"], "rows": p["rows"]} for p in pl],
        "unpaired_rows": unpaired,
        "coolers": coolers,
        "cooling_options": {k: cfg["cooling"][k] for k in ("kind", "redundancy", "clearance_mm", "rear_gap_mm",
                                                            "duty_margin", "modules_stacked")},
        "supply_temp_c": t_sup,
        "design_delta_t_k": dt,
        "calibration": cfg["calibration"],
    }


def input_hash(inputs):
    """sha256 over the canonical JSON of the air inputs, basis strings excluded (wording changes are not physics)."""
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if not k.endswith("basis") and k not in ("name",)}
        if isinstance(o, list):
            return [strip(v) for v in o]
        if isinstance(o, (int, float)) and not isinstance(o, bool):
            return round(float(o), 6)
        return o
    blob = json.dumps(strip(inputs), sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()[:16]


def rack_limits(layout, cfg):
    """Per-rack inlet limit: the configured class limit, lowered to the lowest published device inlet maximum."""
    cls = cfg["classes"][cfg["inlet_class"]]
    key = "allowable_max_c" if cfg["limit_basis"] == "allowable" else "recommended_max_c"
    base = float(cls[key])
    out = {}
    for r in layout["racks"]:
        lim, basis = base, f"class {cfg['inlet_class']} {cfg['limit_basis']} (user-configured {base:g} C)"
        if cfg.get("use_device_inlet_max"):
            dmax, who = _rack_inlet_max(layout, r["id"])
            if dmax is not None and dmax < lim:
                lim, basis = dmax, f"device published inlet max {dmax:g} C ({who}) below the class limit"
        out[r["id"]] = (lim, basis)
    return out


# ------------------------------------------------------------------------------------------- zonal steady model

def pod_model(layout, pod, inputs, cfg, place=None):
    """Twin-shaped description of one pod: racks by (row tag, position), modules, per-row positions.
    `place` (rack -> slot dict from cabling.Hall) overrides positions for the placement search."""
    rk = {r["id"]: r for r in inputs["racks"]}
    cooler = next(c for c in inputs["coolers"] if c["pod"] == pod["id"])
    col = {x: i for i, x in enumerate(pod["columns"])}
    rowtag = {v: k for k, v in pod["rows"].items()}
    racks = []
    if place is None:
        for (tag, pos), rid in pod["slots"].items():
            racks.append((rid, tag, pos, rk[rid]["air_kw"]))
    else:
        for rid, s in place.items():
            if s["row"] in rowtag:
                racks.append((rid, rowtag[s["row"]], col[s["x_mm"]], rk[rid]["air_kw"]))
    m = cooler["module"]
    mods = []
    for end in ("west", "east"):
        for i in range(cooler["modules_per_end"]):
            mods.append({"name": f"{end[0].upper()}{i + 1}", "end": end, "m3h": m["airflow_m3h"],
                         "cap_kw": m["capacity_kw"]})
    return {"racks": sorted(racks, key=lambda t: (t[1], t[2])), "n": len(pod["columns"]), "modules": mods,
            "cooler": cooler}


def _params(cfg):
    return cfg["calibrations"][cfg["calibration"]]


def duty_fraction(pm, cfg, t_sup_c, dt_k):
    """Fan speed (fraction of nameplate) for the modelled rack draw + duty margin, capped at 1."""
    p = _params(cfg)
    demand = sum(p["fan_flow_multiplier"] * kw * 1000.0 / (CP * dt_k) for _, _, _, kw in pm["racks"])
    rho = density(t_sup_c + KELVIN)
    name = sum(mo["m3h"] / 3600.0 * rho * p["module_flow_multiplier"] for mo in pm["modules"])
    need = demand * (1.0 + float(cfg["cooling"]["duty_margin"]))
    return min(1.0, need / name) if name > 0 else 0.0, demand, name


def zonal_steady(pm, cfg, t_sup_c, dt_k, off=(), frac=None):
    """Steady state of the twin's hall model for one pod (see module docstring). Returns per-rack dicts and totals.
    `off` = module names stopped; survivors run at min(1, frac x n/(n - off)) of nameplate."""
    p = _params(cfg)
    t_set = t_sup_c + KELVIN
    n = pm["n"]
    zones = [(r, h) for r in ("A", "B") for h in ("west", "east")]
    zi = {z: i for i, z in enumerate(zones)}
    racks = pm["racks"]
    zone_of = [zi[(tag, "west" if pos < n / 2.0 else "east")] for _, tag, pos, _ in racks]
    m_rack = [p["fan_flow_multiplier"] * kw * 1000.0 / (CP * dt_k) for _, _, _, kw in racks]
    mods = pm["modules"]
    if frac is None:
        frac = duty_fraction(pm, cfg, t_sup_c, dt_k)[0]
    on = [mo["name"] not in off for mo in mods]
    n_on = sum(on)
    f_on = min(1.0, frac * len(mods) / max(n_on, 1)) if off else frac
    t_sup = [t_set] * len(mods)
    # distribution matrix: supply_reach to the near half, split over the two rows
    w = [[(p["supply_reach"] if z[1] == mo["end"] else 1.0 - p["supply_reach"]) / 2.0 for z in zones] for mo in mods]

    def base(pos):
        last = n - 1
        key = "end" if pos in (0, last) else ("next" if pos in (1, last - 1) else "mid")
        return p["recirc_baseline"][key]

    t_hot = t_set + 10.0
    for _ in range(60):
        m_mod = [(mo["m3h"] / 3600.0 * f_on * density(t_sup[k]) * p["module_flow_multiplier"]) if on[k] else 0.0
                 for k, mo in enumerate(mods)]
        sup_d = [sum(w[k][j] * m_mod[k] for k in range(len(mods))) for j in range(4)]
        dem = [0.0] * 4
        for i, j in enumerate(zone_of):
            dem[j] += m_rack[i]
        net = [sup_d[j] - dem[j] for j in range(4)]
        sur = [max(x, 0.0) for x in net]
        defi = [max(-x, 0.0) for x in net]
        mov = p["zone_coupling"] * min(sum(sur), sum(defi))
        trans = [0.0] * 4
        if mov > 1e-9:
            trans = [(-mov * sur[j] / sum(sur)) + (mov * defi[j] / sum(defi)) for j in range(4)]
        sup = [sup_d[j] + trans[j] for j in range(4)]
        deficit = [max(dem[j] - sup[j], 0.0) for j in range(4)]
        zphi = [deficit[j] / max(dem[j], 1e-9) for j in range(4)]
        phi = [min(max(base(pos) + p["recirc_gain"] * zphi[zone_of[i]] ** p["recirc_exponent"], 0.0),
                   p["max_recirc_fraction"]) for i, (_, _, pos, _) in enumerate(racks)]
        for _ in range(4):
            rec = [0.0] * 4
            for i, j in enumerate(zone_of):
                rec[j] += phi[i] * m_rack[i]
            short = [deficit[j] - rec[j] for j in range(4)]
            if all(s <= 1e-6 for s in short):
                break
            bump = [max(s, 0.0) / max(dem[j], 1e-9) for j, s in enumerate(short)]
            phi = [min(max(phi[i] + bump[zone_of[i]], 0.0), p["max_recirc_fraction"]) for i in range(len(racks))]
        drawn = [0.0] * 4
        for i, j in enumerate(zone_of):
            drawn[j] += (1.0 - phi[i]) * m_rack[i]
        spill = [max(sup[j] - drawn[j], 0.0) for j in range(4)]
        # cold zones: direct supply at module temperatures + migrated air at the donors' pooled temperature
        flux = [sum(w[k][j] * m_mod[k] * t_sup[k] for k in range(len(mods))) for j in range(4)]
        gives = [max(-x, 0.0) for x in trans]
        takes = [max(x, 0.0) for x in trans]
        t_cold = [flux[j] / sup_d[j] if sup_d[j] > 1e-9 else t_set for j in range(4)]
        for _ in range(10):
            pooled = sum(gives)
            t_pool = sum(gives[j] * t_cold[j] for j in range(4)) / pooled if pooled > 1e-9 else 0.0
            t_cold = [(flux[j] + takes[j] * t_pool) / (sup_d[j] + takes[j]) if (sup_d[j] + takes[j]) > 1e-9
                      else t_set for j in range(4)]
        # hot aisle, closed form: sum m (T_ex - T_hot) + sum spill (T_cold - T_hot) = 0, T_ex = T_in + P / (m cp)
        num = den = 0.0
        for i, (_, _, _, kw) in enumerate(racks):
            tc = t_cold[zone_of[i]]
            num += m_rack[i] * ((1 - phi[i]) * tc) + kw * 1000.0 / CP
            den += m_rack[i] * (1 - phi[i])
        for j in range(4):
            num += spill[j] * t_cold[j]
            den += spill[j]
        t_hot_new = num / den if den > 1e-9 else t_set
        # coils: capacity cap on each module (return = hot aisle temperature at steady state)
        t_sup_new = []
        for k, mo in enumerate(mods):
            if m_mod[k] > 1e-6:
                floor = t_hot_new - mo["cap_kw"] * 1000.0 / (m_mod[k] * CP)
                t_sup_new.append(max(t_set, floor))
            else:
                t_sup_new.append(t_set)
        done = abs(t_hot_new - t_hot) < 1e-7 and max(abs(a - b) for a, b in zip(t_sup, t_sup_new)) < 1e-7
        t_hot = t_hot_new
        t_sup = [0.5 * (a + b) for a, b in zip(t_sup, t_sup_new)] if not done else t_sup_new
        if done:
            break
    rows = []
    for i, (rid, tag, pos, kw) in enumerate(racks):
        tc = t_cold[zone_of[i]]
        t_in = (1 - phi[i]) * tc + phi[i] * t_hot
        ppk = min(max(phi[i] * p["peak_multiplier"], 0.0), 1.0)
        t_pk = (1 - ppk) * tc + ppk * t_hot
        rows.append({"rack": rid, "row": tag, "pos": pos, "air_kw": kw, "live": kw > 0,
                     "inlet_c": t_in - KELVIN, "inlet_peak_c": t_pk - KELVIN, "recirc": phi[i]})
    saturated = [mo["name"] for k, mo in enumerate(mods) if t_sup[k] > t_set + 1e-3]
    return {"racks": rows, "t_hot_c": t_hot - KELVIN, "t_cold_c": [t - KELVIN for t in t_cold],
            "zone_net_kgs": [sup[j] - dem[j] for j in range(4)], "saturated": saturated, "fan_fraction": f_on,
            "modules_off": list(off)}


def scenarios(pm, n1=True):
    """design (all modules on) plus, with n1, each single module off."""
    out = [("design", ())]
    if n1:
        out += [(f"N-1 {mo['name']}", (mo["name"],)) for mo in pm["modules"]]
    return out


def evaluate(layout, inputs, cfg, limits, place=None, n1=True):
    """Zonal evaluation of every pod in every scenario. Returns {cost, over, per_rack {design...}, scen[]}."""
    pl, _ = pods(layout)
    t_sup = inputs["supply_temp_c"]
    dt = inputs["design_delta_t_k"]
    per_scen = {}
    for pod in pl:
        pm = pod_model(layout, pod, inputs, cfg, place)
        frac = duty_fraction(pm, cfg, t_sup, dt)[0]
        for name, off in scenarios(pm, n1):
            res = zonal_steady(pm, cfg, t_sup, dt, off=off, frac=frac)
            per_scen[f"{pod['id']} {name}"] = res
    design = {}
    for key, res in per_scen.items():
        if key.endswith(" design"):
            for x in res["racks"]:
                design[x["rack"]] = x
    over = 0
    peaks, expo, means = {}, {}, {}
    for key, res in per_scen.items():
        live = [x for x in res["racks"] if x["live"]]
        if not live:
            continue
        kw = sum(x["air_kw"] for x in live)
        peaks[key] = max(x["inlet_peak_c"] for x in live) - t_sup
        # heat at risk: each rack's peak inlet rise weighted by the heat it rejects to air
        expo[key] = sum(x["air_kw"] * (x["inlet_peak_c"] - t_sup) for x in live) / kw
        means[key] = sum(x["air_kw"] * (x["inlet_c"] - t_sup) for x in live) / kw
        over += sum(1 for x in live if x["inlet_peak_c"] > limits[x["rack"]][0])
    dk = [k for k in peaks if k.endswith(" design")]
    nk = [k for k in peaks if not k.endswith(" design")] or dk
    d_expo = max(expo[k] for k in dk) if dk else 0.0
    n1_expo = max(expo[k] for k in nk) if nk else 0.0
    cost = d_expo + n1_expo
    return {"cost": cost, "over": over,
            "design_exposure_k": d_expo, "n1_exposure_k": n1_expo,
            "design_peak_rise_k": max((peaks[k] for k in dk), default=0.0),
            "n1_peak_rise_k": max((peaks[k] for k in nk), default=0.0),
            "mean_rise_k": max((means[k] for k in dk), default=0.0),
            "design": design, "scenarios": per_scen}


# --------------------------------------------------------------------------------------------- status / attach

STATUS_LABEL = {
    "not-run": "No twin or CFD run for these inputs",
    "twin-estimate": "Twin estimate (reduced-order model, not CFD)",
    "cfd-run": "CFD run for these inputs",
    "stale": "Inputs changed since the last run",
}


def attach(layout, runs=None, cfg=None, case=None):
    """Write layout['thermal'] from the layout and the run registry (list of run dicts, newest last)."""
    cfg = cfg or config_from((layout.get("request") or {}).get("thermal"))
    inputs = air_inputs(layout, cfg)
    h = input_hash(inputs)
    limits = rack_limits(layout, cfg)
    runs = list(runs or [])
    for r in runs:
        r["current"] = r.get("input_hash") == h
    cur = [r for r in runs if r["current"]]
    cfd = [r for r in cur if r.get("kind") == "cfd-run" and r.get("state", "complete") == "complete"]
    twin = [r for r in cur if r.get("kind") == "twin-estimate"]
    if cfd:
        status, best = "cfd-run", cfd[-1]
    elif twin:
        status, best = "twin-estimate", twin[-1]
    elif runs:
        status, best = "stale", runs[-1]
    else:
        status, best = "not-run", None
    per_rack, hot = {}, []
    src = best.get("per_rack") if best else None
    for r in layout["racks"]:
        lim, lb = limits[r["id"]]
        e = {"limit_c": lim, "limit_basis": lb, "inlet_c": None, "inlet_peak_c": None, "margin_c": None,
             "source": None}
        x = (src or {}).get(r["id"])
        if x and x.get("inlet_c") is not None:
            pk = x.get("inlet_peak_c", x["inlet_c"])
            e.update(inlet_c=round(x["inlet_c"], 2), inlet_peak_c=round(pk, 2), margin_c=round(lim - pk, 2),
                     source=best["kind"], run=best["id"], stale=status == "stale")
            if lim - pk < float(cfg["hot_margin_k"]) and float((r.get("totals") or {}).get("to_air_kw") or 0) > 0:
                hot.append(r["id"])
        per_rack[r["id"]] = e
    air_kw = sum(x["air_kw"] for x in inputs["racks"])
    q = sum(x["airflow_m3s"] for x in inputs["racks"])
    layout["thermal"] = {
        "schema": SCHEMA,
        "status": status,
        "status_label": STATUS_LABEL[status],
        "input_hash": h,
        "inputs_summary": {"air_kw": round(air_kw, 1), "airflow_m3s": round(q, 2), "airflow_cfm": round(q * M3S_TO_CFM),
                           "racks": len(inputs["racks"]), "pods": len(inputs["pods"]),
                           "unpaired_rows": inputs["unpaired_rows"], "containment": inputs["containment"]["kind"],
                           "coolers": inputs["coolers"], "supply_temp_c": inputs["supply_temp_c"],
                           "design_delta_t_k": inputs["design_delta_t_k"], "calibration": cfg["calibration"]},
        "limit": {"class": cfg["inlet_class"], "basis": cfg["limit_basis"],
                  "max_c": float(cfg["classes"][cfg["inlet_class"]][
                      "allowable_max_c" if cfg["limit_basis"] == "allowable" else "recommended_max_c"]),
                  "source": "user-configured (data/thermal.yaml classes); per rack lowered to the lowest published "
                            "device inlet maximum", "hot_margin_k": cfg["hot_margin_k"]},
        "runs": [{k: v for k, v in r.items() if k != "per_rack"} for r in runs],
        "latest": {"cfd": (cfd[-1]["id"] if cfd else None), "twin": (twin[-1]["id"] if twin else None),
                   "any": runs[-1]["id"] if runs else None},
        "per_rack": per_rack,
        "hot_spots": hot,
        "verdict": (best or {}).get("verdict"),
        "case": case or (layout.get("thermal") or {}).get("case"),
    }
    if (layout.get("thermal_placement")):
        layout["thermal"]["placement"] = layout.pop("thermal_placement")
    return layout["thermal"]


# ------------------------------------------------------------------------------------------------- placement

def place(layout, options=None, cabling_options=None):
    """Air-load + cabling placement. Moves racks in place (same slots, cabling constraints), re-routes the cables
    with cabling.py, and records layout['thermal_placement'] (merged into thermal by attach()). Returns that record."""
    from . import cabling
    cfg = config_from(options)
    popt = cfg["placement"]
    copt = cabling_options or ((layout.get("request") or {}).get("cabling") or {})
    rules = cabling.rules_from(copt)
    rules["_fabric_tech"] = cabling.resolve_tech(rules, layout)
    allowed = copt.get("media") or None
    hall = cabling.Hall(layout, rules)
    groups = cabling.Groups(layout, hall, rules, allowed)
    cp = dict({"keep_pods": True, "cooling_rows": True}, **(copt.get("placement") or {}))
    pl = cabling.Placement(layout, hall, groups, rules, cp)
    inputs = air_inputs(layout, cfg)
    limits = rack_limits(layout, cfg)
    n1 = bool(popt.get("n1", True))
    wa, wc = float(popt["w_air"]), float(popt["w_cable"])

    def air(place_):
        return evaluate(layout, inputs, cfg, limits, place=place_, n1=n1)

    p0 = dict(pl.place0)
    c0, a0 = pl.obj.total(p0), air(p0)
    e0, j0 = max(c0[1], 1e-9), max(a0["cost"], 1e-9)

    def score(cab, ar):
        return (cab[0], ar["over"], wc * cab[1] / e0 + wa * ar["cost"] / j0)

    place_ = dict(p0)
    cur_c, cur_a = c0, a0
    cur = score(cur_c, cur_a)
    rnd = random.Random(popt.get("seed", 1))
    movable = [r for r in sorted(place_) if r not in pl.fixed]
    iters = popt.get("iters") or min(6000, 150 * len(movable))
    best = (cur, dict(place_), cur_c, cur_a)
    t0 = 0.05
    for it in range(int(iters)):
        if len(movable) < 2:
            break
        r, s = rnd.sample(movable, 2)
        if place_[r]["id"] == place_[s]["id"]:
            continue
        if not (pl.slot_ok(r, place_[s]) and pl.slot_ok(s, place_[r])):
            continue
        place_[r], place_[s] = place_[s], place_[r]
        if place_[r]["row"] != place_[s]["row"] and not pl.rows_ok(place_, {place_[r]["row"], place_[s]["row"]}):
            place_[r], place_[s] = place_[s], place_[r]
            continue
        nc, na = pl.obj.total(place_), air(place_)
        new = score(nc, na)
        t = max(t0 * (1 - it / iters), 1e-6)
        accept = new[:2] < cur[:2] or (new[:2] == cur[:2] and (new[2] <= cur[2] or rnd.random() < math.exp(-(new[2] - cur[2]) / t)))
        if accept:
            cur, cur_c, cur_a = new, nc, na
            if new < best[0]:
                best = (new, dict(place_), nc, na)
        else:
            place_[r], place_[s] = place_[s], place_[r]
    _, place_, cur_c, cur_a = best
    order_before = {r["id"]: f"{r['position']['row']}-{r['position']['index']}" for r in layout["racks"]}
    moved = cabling.apply_placement(layout, hall, place_)
    hall = cabling.Hall(layout, rules)
    cabling._pipe_lengths(layout, hall, rules)
    cabling.route_and_check(layout, hall, rules, copt, allowed)

    def summ(c, a):
        return {"cable_total_m": round(c[2] / 1000, 1), "cable_max_m": round(c[3] / 1000, 1), "over_reach": int(c[0]),
                "cable_energy": round(c[1] / 1000, 1), "air_cost_k": round(a["cost"], 3),
                "design_exposure_k": round(a["design_exposure_k"], 3), "n1_exposure_k": round(a["n1_exposure_k"], 3),
                "design_peak_rise_k": round(a["design_peak_rise_k"], 2), "n1_peak_rise_k": round(a["n1_peak_rise_k"], 2),
                "mean_rise_k": round(a["mean_rise_k"], 3), "rack_scenarios_over_limit": a["over"],
                "max_design_inlet_peak_c": round(max((x["inlet_peak_c"] for x in a["design"].values() if x["live"]),
                                                     default=0.0), 2)}
    rec = {
        "objective": ("lexicographic: cable links over reach, then rack-scenario pairs over the inlet limit, then "
                      f"{wc:g} x cable energy / start + {wa:g} x air cost / start; air cost = {popt['air_cost']} "
                      "from the zonal twin model over design" + (" and every single fan wall module off" if n1 else "")),
        "weights": {"w_air": wa, "w_cable": wc}, "seed": popt.get("seed", 1), "iters": int(iters),
        "evaluator": f"zonal steady state of the digital twin ({cfg['calibration']} calibration)",
        "before": dict(summ(c0, a0), order=order_before),
        "after": dict(summ(cur_c, cur_a), order={r["id"]: r["position"].get("slot") for r in layout["racks"]}),
        "moved": moved,
        "constraints": ["cabling.py slot constraints (pods, liquid rows within CDU capacity, fixed racks)",
                        "cable reach: links over reach never increase (first key)"],
    }
    layout["thermal_placement"] = rec
    return rec
