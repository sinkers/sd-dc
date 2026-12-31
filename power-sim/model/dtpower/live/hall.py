"""One hall, every layer the 3D hall view draws: jobs, power, coolant and heat, network.

Power comes straight from the live simulation (rack DC and AC kW, busway kW and loading). Coolant, heat and network
traffic are derived from it here, with every constant below labelled: the simulation has no thermal or network
model of its own, so these are steady-state estimates for showing where the load goes, not a cooling or network
design.

- Heat: all rack AC power ends up as heat. A share goes to the liquid loop, the rest to air.
- Coolant: each rack's secondary flow is fixed, sized for its maximum liquid heat at the design temperature rise,
  so its return temperature rises with load. CDUs are assigned rows in order (the site model has no pipe data).
- Network: NVLink inside the rack and scale-out between racks, as a fraction of published line rate set by the
  workload's phase: a training job's compute phase loads NVLink, its comm phase loads scale-out.
"""

from __future__ import annotations

from . import rack as rackmod

# coolant (estimates unless a source is given)
LIQUID_SHARE = 0.85          # estimate: share of a liquid-cooled GPU rack's heat taken by the cold plates
CP_KJ_KGK = 3.95             # PG25 propylene glycol, about 25 °C (published property tables, rounded)
RHO_KG_L = 1.02              # PG25 density (published property tables, rounded)
SUPPLY_C = 30.0              # estimate: CDU secondary supply temperature
DESIGN_DT_K = 10.0           # estimate: secondary rise at a rack's maximum heat
# network (published line rates; utilisation by phase is an estimate)
NVLINK_TBPS = 130.0          # GB300 NVL72: 130 TB/s NVLink bandwidth per rack (NVIDIA, published)
SCALEOUT_GBPS_PER_GPU = 800  # GB300: one 800 Gb/s ConnectX-8 SuperNIC per GPU (NVIDIA, published)
PHASE_NET = {                # estimate: (NVLink share, scale-out share) of line rate in each phase
    "compute": (0.45, 0.05), "comm": (0.20, 0.85), "optimizer": (0.10, 0.10), "init": (0.05, 0.30),
    "ckpt": (0.05, 0.60), "serving": (0.30, 0.04), "idle": (0.0, 0.002), "halted": (0.0, 0.002),
    "failed": (0.0, 0.002), "draining": (0.10, 0.02),
}
BASIS = {
    "power": "live simulation: rack DC/AC kW, busway kW and loading",
    "heat": f"estimate: rack AC kW is heat; {LIQUID_SHARE:.0%} to liquid, the rest to air",
    "coolant": (f"estimate: PG25, supply {SUPPLY_C:g} °C, flow per rack fixed for its maximum liquid heat at "
                f"{DESIGN_DT_K:g} K rise; CDUs take rows in order (no pipe data in the site model)"),
    "network": (f"NVLink {NVLINK_TBPS:g} TB/s per rack and {SCALEOUT_GBPS_PER_GPU} Gb/s scale-out per GPU "
                "(published line rates); utilisation by workload phase is an estimate"),
}


def _flow_kg_s(max_kw: float) -> float:
    return LIQUID_SHARE * max_kw / (CP_KJ_KGK * DESIGN_DT_K)


def _rack_phase(s, i: int) -> tuple[str, str, str, float]:
    """(workload id, workload type, phase, utilisation 0-1) for rack i."""
    wid, k = s.wl.where[i]
    w = s.wl.w[wid]
    o = w.get("obj")
    if w["type"] == "training":
        phase = "failed" if o.state == "failed" else o.phase(s.t)
    elif w["type"] == "inference":
        phase = "serving" if o and o.state == "serving" else (o.state if o else "idle")
    else:
        phase = "idle"
    return wid, w["type"], phase, s.wl.level(i)


def hall_view(s, hall: str) -> dict:
    """Live layers for one hall (for example "H1")."""
    with s.lock:
        g, el = s.g, s.el
        idx = [i for i, r in enumerate(g.racks) if r["hall"] == hall]
        if not idx:
            raise KeyError(hall)
        block = g.racks[idx[0]]["block"]
        racks, rows = [], {}
        for i in idx:
            r = g.racks[i]
            wid, wtype, phase, util = _rack_phase(s, i)
            heat = s.rack_ac[i]
            liq = heat * LIQUID_SHARE
            m = _flow_kg_s(r["max_kw"])
            ret = SUPPLY_C + liq / (m * CP_KJ_KGK)
            nv, so = PHASE_NET.get(phase, (0.0, 0.0))
            racks.append({
                "id": r["id"], "row": r["row"], "front": r.get("front", "N"), "workload": wid, "type": wtype, "phase": phase,
                "util_pct": round(100 * util, 1), "dc_kw": round(s.rack_dc[i], 2), "ac_kw": round(heat, 2),
                "load_pct": round(100 * s.rack_dc[i] / r["max_kw"], 1),
                "liquid_kw": round(liq, 2), "air_kw": round(heat - liq, 2),
                "flow_lpm": round(m / RHO_KG_L * 60, 1), "supply_c": SUPPLY_C, "return_c": round(ret, 2),
                "nvlink_tbps": round(NVLINK_TBPS * nv, 2),
                "scaleout_gbps": round(SCALEOUT_GBPS_PER_GPU * rackmod.GPUS * so, 1),
                "busways": [f["node"] for f in r.get("feeds", [])],
            })
            rows.setdefault(r["row"], []).append(racks[-1])
        # CDUs: in id order, an equal number per pair of rows (estimate: the model has no pipe data)
        cdus = sorted(k for k in g.nodes if g.nodes[k]["kind"] == "cdu" and g.nodes[k].get("block") == block)
        row_ids = sorted(rows)
        cdu_out = []
        if cdus and row_ids:
            per = max(1, len(cdus) // max(1, len(row_ids) // 2 or 1))
            groups = [row_ids[j:j + 2] for j in range(0, len(row_ids), 2)]
            for gi, grp in enumerate(groups):
                mine = cdus[gi * per:(gi + 1) * per] or cdus[-1:]
                rk = [x for rw in grp for x in rows[rw]]
                liq = sum(x["liquid_kw"] for x in rk)
                design = sum(LIQUID_SHARE * g.racks[g.rack_index[x["id"]]]["max_kw"] for x in rk)
                m = sum(_flow_kg_s(g.racks[g.rack_index[x["id"]]]["max_kw"]) for x in rk)
                ret = SUPPLY_C + liq / (m * CP_KJ_KGK) if m else SUPPLY_C
                for c in mine:
                    cdu_out.append({"id": c, "rows": grp, "kw": round(liq / len(mine), 1),
                                    "load_pct": round(100 * liq / design, 1) if design else 0.0,
                                    "flow_lpm": round(m / RHO_KG_L * 60 / len(mine), 1),
                                    "supply_c": SUPPLY_C, "return_c": round(ret, 2),
                                    "elec_kw": round(el.P[c], 1)})
        # air side: rack air share plus every support rack in the hall, shared by the fan walls
        support = sum(s.support_kw[j] for j, x in enumerate(g.support) if x["hall"] == hall)
        air = sum(x["air_kw"] for x in racks) + support
        walls = sorted(k for k in g.nodes if g.nodes[k]["kind"] == "crah" and g.nodes[k].get("block") == block)
        fans = [{"id": k, "kw": round(air / len(walls), 1), "elec_kw": round(el.P[k], 1)} for k in walls]
        bus = sorted({b for x in racks for b in x["busways"]})
        busways = [{"id": b, "kw": round(el.P[b], 1), "a": round(el.I[b], 1),
                    "load_pct": None if el.loading_pct(b) is None else round(el.loading_pct(b), 1),
                    "rating_a": g.nodes[b].get("rating", {}).get("current_a")} for b in bus]
        work = {}
        for x in racks:
            w = work.setdefault(x["workload"], {"id": x["workload"], "type": x["type"], "racks": 0, "gpus": 0,
                                                "dc_kw": 0.0, "phase": x["phase"]})
            w["racks"] += 1
            w["gpus"] += rackmod.GPUS
            w["dc_kw"] = round(w["dc_kw"] + x["dc_kw"], 1)
        tot_liq = sum(x["liquid_kw"] for x in racks)
        return {
            "hall": hall, "block": block, "t": round(s.t, 2), "racks": racks, "cdus": cdu_out, "fan_walls": fans,
            "busways": busways, "workloads": list(work.values()),
            "totals": {"dc_kw": round(sum(x["dc_kw"] for x in racks), 1),
                       "ac_kw": round(sum(x["ac_kw"] for x in racks), 1), "liquid_kw": round(tot_liq, 1),
                       "air_kw": round(air, 1), "support_kw": round(support, 1),
                       "nvlink_tbps": round(sum(x["nvlink_tbps"] for x in racks), 1),
                       "scaleout_tbps": round(sum(x["scaleout_gbps"] for x in racks) / 1000, 2)},
            "basis": BASIS,
        }
