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
# network: line rates come from the site profile's rack block (`profile.rack`); utilisation by phase is an estimate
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
}


def _even_elevation(shelves: int, trays: int, switches: int, top_u: int = 42) -> dict:
    """A plain rack front when the site gives no elevation: shelves top and bottom, compute trays either side of
    the switch trays, packed from the top (illustrative)."""
    u = top_u
    out = {"shelf_u": [], "compute_u": [], "switch_u": []}
    for key, n in (("shelf_u", shelves - shelves // 2), ("compute_u", trays - trays // 2), ("switch_u", switches),
                   ("compute_u", trays // 2), ("shelf_u", shelves // 2)):
        out[key] += list(range(u, u - n, -1))
        u -= n
    return out


def rack_spec(g, idx: list[int]) -> dict:
    """What the hall view needs to know about the racks in it: from the site profile's `rack` block where the site
    gives it, otherwise from the rack model and the graph. Line rates without a source in the profile are zero."""
    p = g.profile.get("rack", {})
    r0 = g.racks[idx[0]]
    gpus = int(p.get("gpus", rackmod.GPUS))
    rate = float(p.get("scaleout_gbps_per_gpu", 0.0))
    return {
        "name": p.get("name", "GPU rack"),
        "gpus": gpus,
        "gpus_per_tray": int(p.get("gpus_per_tray", rackmod.GPUS // rackmod.TRAYS)),
        "cpus_per_tray": int(p.get("cpus_per_tray", rackmod.CPUS // rackmod.TRAYS)),
        "liquid_share": LIQUID_SHARE,
        "gpu_board_kw": round(sum(rackmod.PARTS["gpu"][1:]), 3),
        "max_kw": max(g.racks[i]["max_kw"] for i in idx),
        "nvlink_tbps": float(p.get("nvlink_tbps", 0.0)),
        "scaleout_gbps_per_gpu": rate,
        "scaleout_tbps": round(rate * gpus / 1000, 3),
        "busways_per_rack": len(r0.get("feeds", [])),
        "elevation": p.get("elevation") or _even_elevation(r0.get("shelves", 8), rackmod.TRAYS, rackmod.SWITCH_TRAYS),
        "source": p.get("source", "rack model defaults; no rack block in the site profile"),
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
        spec = rack_spec(g, idx)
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
                "nvlink_tbps": round(spec["nvlink_tbps"] * nv, 2),
                "scaleout_gbps": round(spec["scaleout_gbps_per_gpu"] * spec["gpus"] * so, 1),
                "busways": [f["node"] for f in r.get("feeds", [])],
                "busway_letters": [f.get("busway", "") for f in r.get("feeds", [])],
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
            w["gpus"] += spec["gpus"]
            w["dc_kw"] = round(w["dc_kw"] + x["dc_kw"], 1)
        tot_liq = sum(x["liquid_kw"] for x in racks)
        ratings = [b["rating_a"] for b in busways if b["rating_a"]]
        spec["busway_rating_a"] = max(ratings) if ratings else None
        return {
            "hall": hall, "block": block, "t": round(s.t, 2), "racks": racks, "cdus": cdu_out, "fan_walls": fans,
            "busways": busways, "workloads": list(work.values()),
            "totals": {"dc_kw": round(sum(x["dc_kw"] for x in racks), 1),
                       "ac_kw": round(sum(x["ac_kw"] for x in racks), 1), "liquid_kw": round(tot_liq, 1),
                       "air_kw": round(air, 1), "support_kw": round(support, 1),
                       "nvlink_tbps": round(sum(x["nvlink_tbps"] for x in racks), 1),
                       "scaleout_tbps": round(sum(x["scaleout_gbps"] for x in racks) / 1000, 2)},
            "spec": spec,
            "basis": {**BASIS, "network": (f"NVLink {spec['nvlink_tbps']:g} TB/s per rack and "
                                           f"{spec['scaleout_gbps_per_gpu']:g} Gb/s scale-out per GPU (site profile: "
                                           f"{spec['source']}); utilisation by workload phase is an estimate")},
        }
