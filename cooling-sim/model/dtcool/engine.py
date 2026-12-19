"""Year runs, design-point sizing, aggregation.

`run(sf)` runs every year of the site's climate hour by hour and returns a
JSON-serialisable result: summary, per-year figures and their spread, monthly
figures, sizing, assumptions (every value used, with source and grade) and
checks (energy balance per hour, climate QA, no null used). `size(sf)` is the
design point alone.

Several climate years: the summary is annualised over all of them (energy and
water are the mean year, peaks the worst of any year, hour counts the mean),
`years` holds each year and `spread` the min / median / max of the headline
figures.
"""

from __future__ import annotations

from statistics import median

from . import climate as climate_mod
from .climate import Climate
from .params import CONSTANTS, SiteFile
from .site import Site
from .synthclimate import generate

BALANCE_TOL_KW = 1e-3          # 1 W
SPREAD_KEYS = ("site_mwh", "pue", "water_ml", "worst_hour_site_kw", "water_peak_hour_kl", "water_peak_day_kl",
               "comp_mwh")


class ClimateError(ValueError):
    pass


def load_climate(sf: SiteFile) -> Climate:
    cl = sf.data["climate"]
    if "synthetic" in cl:
        c = generate(cl["synthetic"])
    else:
        path = sf.dir / cl["file"]
        try:
            c = climate_mod.load(path, source=cl.get("source", ""))
        except ValueError as e:
            if "pressure" not in str(e):
                raise
            from .psychro import pressure_kpa
            c = climate_mod.load(path, pressure_kpa=pressure_kpa(sf.root().sub("site").num("altitude_m")),
                                 source=cl.get("source", ""))
    c.meta.notes = list(c.meta.notes) + [f"climate grade {cl.get('grade')}"]
    return c


def size(sf: SiteFile, site: Site | None = None) -> dict:
    s = site or Site(sf)
    loops = {lp.id: lp.size(s.it_kw, s.design_db, s.design_wb) for lp in s.loops}
    steady = s.hour(s.design_db, s.design_wb)
    rech = s.hour(s.design_db, s.design_wb, recharging=True)
    for lp, hs, hr in zip(s.loops, steady["loops"], rech["loops"]):
        loops[lp.id]["design_steady"] = _loop_point(hs)
        loops[lp.id]["design_recharging"] = _loop_point(hr)
    out = {
        "design_db_c": s.design_db, "design_wb_c": s.design_wb, "design_source": s.design_source,
        "loops": loops,
        "design_point": {
            "basis": "every loop at design dry bulb / wet bulb, full IT, storage recharging",
            "site_kw": rech["site_kw"], "pue": rech["site_kw"] / s.it_kw,
            "recharge_uplift_kw": sum(v["recharge_uplift_kw"] for v in loops.values()),
            "site_kw_steady": steady["site_kw"], "pue_steady": steady["site_kw"] / s.it_kw,
            "site_kw_recharge_increment": rech["site_kw"] - steady["site_kw"],
            "breakdown": _breakdown(rech),
        },
    }
    if s.firm_kw:
        out["design_point"]["firm_supply_kw"] = s.firm_kw
        out["design_point"]["site_over_firm"] = rech["site_kw"] / s.firm_kw
    return out


def _loop_point(h) -> dict:
    u = h.unit
    return {"q_kw": h.q_kw, "comp_kw": u.comp_kw, "fan_kw": u.fan_kw, "mode": u.mode, "air_on_c": u.air_on_c,
            "free_fraction": u.free_fraction, "pads_on": u.pads_on, "water_l_per_h": u.water_l,
            "t_supply_achieved_c": u.t_supply_achieved_c}


def _breakdown(h: dict) -> dict:
    return {k: h[k] for k in ("it_kw", "comp_kw", "unit_fan_kw", "unit_aux_kw", "pump_kw", "terminal_fan_kw", "ups_loss_kw",
                              "mech_ups_loss_kw", "house_kw", "tx_loss_kw")}


def run_year(s: Site, c: Climate, hourly: bool = False) -> dict:
    n = len(c)
    idx = c.local_index()
    L = {lp.id: dict(comp_kwh=0.0, fan_kwh=0.0, aux_kwh=0.0, water_l=0.0, comp_hours=0, free_hours=0, mixed_hours=0,
                     mechanical_hours=0, pad_hours=0, peak_hour_l=0.0, hours_over_target=0, hours_over_limit=0,
                     t_supply_max_c=-1e9, day_l={}) for lp in s.loops}
    mon = [dict(site_mwh=0.0, water_kl=0.0, comp_hours={lp.id: 0 for lp in s.loops},
                pad_hours={lp.id: 0 for lp in s.loops}) for _ in range(12)]
    tot = dict(site_kwh=0.0, it_kwh=0.0, comp_kwh=0.0, water_l=0.0, free_hours=0)
    day_l: dict[int, float] = {}
    worst = None
    peak_water_h = 0.0
    resid = 0.0
    rows = [] if hourly else None
    for i in range(n):
        db, wb = c.t_db[i], c.t_wb[i]
        h = s.hour(db, wb)
        m, d = idx[i]
        # V5: every loop rejects its heat plus the compressor input; the site total is its parts
        for lh in h["loops"]:
            resid = max(resid, abs(lh.unit.heat_rejected_kw - (lh.q_kw + lh.unit.comp_kw)))
        parts = sum(h[k] for k in ("it_kw", "comp_kw", "unit_fan_kw", "unit_aux_kw", "pump_kw", "terminal_fan_kw", "ups_loss_kw",
                                   "mech_ups_loss_kw", "house_kw", "tx_loss_kw"))
        resid = max(resid, abs(h["site_kw"] - parts))
        all_free = True
        for lp, lh in zip(s.loops, h["loops"]):
            a, u = L[lp.id], lh.unit
            a["comp_kwh"] += u.comp_kw
            a["fan_kwh"] += u.fan_kw
            a["aux_kwh"] += u.aux_kw
            a["water_l"] += u.water_l
            a["comp_hours"] += u.comp_kw > 0
            a[f"{u.mode}_hours"] = a.get(f"{u.mode}_hours", 0) + 1
            all_free &= u.mode in ("free", "off")
            a["pad_hours"] += u.pads_on
            a["peak_hour_l"] = max(a["peak_hour_l"], u.water_l)
            a["hours_over_target"] += lh.over_target
            a["hours_over_limit"] += lh.over_limit
            a["t_supply_max_c"] = max(a["t_supply_max_c"], u.t_supply_achieved_c)
            a["day_l"][d] = a["day_l"].get(d, 0.0) + u.water_l
            mon[m]["comp_hours"][lp.id] += u.comp_kw > 0
            mon[m]["pad_hours"][lp.id] += u.pads_on
        tot["free_hours"] += all_free
        tot["site_kwh"] += h["site_kw"]
        tot["it_kwh"] += h["it_kw"]
        tot["comp_kwh"] += h["comp_kw"]
        tot["water_l"] += h["water_l"]
        day_l[d] = day_l.get(d, 0.0) + h["water_l"]
        peak_water_h = max(peak_water_h, h["water_l"])
        mon[m]["site_mwh"] += h["site_kw"] / 1000
        mon[m]["water_kl"] += h["water_l"] / 1000
        if worst is None or h["site_kw"] > worst[0]:
            worst = (h["site_kw"], i, db, wb)
        if hourly:
            rows.append({"hour": i + 1, "t_db_c": db, "t_wb_c": wb, "site_kw": round(h["site_kw"], 2),
                         "water_l": round(h["water_l"], 2),
                         "loops": {lp.id: {"mode": lh.unit.mode, "comp_kw": round(lh.unit.comp_kw, 2),
                                           "fan_kw": round(lh.unit.fan_kw, 2), "water_l": round(lh.unit.water_l, 2),
                                           "pads_on": lh.unit.pads_on,
                                           "t_supply_c": round(lh.unit.t_supply_achieved_c, 2)}
                                   for lp, lh in zip(s.loops, h["loops"])}})
    loops = {}
    for lid, a in L.items():
        loops[lid] = {"comp_mwh": a["comp_kwh"] / 1000, "fan_mwh": a["fan_kwh"] / 1000, "aux_mwh": a["aux_kwh"] / 1000,
                      "comp_hours": a["comp_hours"], "free_hours": a.get("free_hours", 0),
                      "mixed_hours": a.get("mixed_hours", 0), "mechanical_hours": a.get("mechanical_hours", 0),
                      "pad_hours": a["pad_hours"], "water_ml": a["water_l"] / 1e6,
                      "water_peak_hour_kl": a["peak_hour_l"] / 1000,
                      "water_peak_day_kl": max(a["day_l"].values(), default=0.0) / 1000,
                      "hours_over_target": a["hours_over_target"], "hours_over_limit": a["hours_over_limit"],
                      "t_supply_max_c": a["t_supply_max_c"]}
    site_mwh = tot["site_kwh"] / 1000
    it_mwh = tot["it_kwh"] / 1000
    out = {
        "year": c.label, "hours": n,
        "site_mwh": site_mwh, "it_mwh": it_mwh, "overhead_mwh": site_mwh - it_mwh,
        "pue": tot["site_kwh"] / tot["it_kwh"], "comp_mwh": tot["comp_kwh"] / 1000,
        "worst_hour_site_kw": worst[0], "worst_hour_pue": worst[0] / s.it_kw, "worst_hour": worst[1] + 1,
        "worst_hour_t_db_c": worst[2], "worst_hour_t_wb_c": worst[3],
        "free_cooling_hours": tot["free_hours"],
        "water_ml": tot["water_l"] / 1e6, "water_peak_hour_kl": peak_water_h / 1000,
        "water_peak_day_kl": max(day_l.values(), default=0.0) / 1000,
        "wue_l_per_kwh": tot["water_l"] / tot["it_kwh"],
        "loops": loops,
        "monthly": mon,
        "balance_max_residual_w": resid * 1000,
    }
    if hourly:
        out["hourly"] = rows
    return out


def _combine(ys: list[dict]) -> dict:
    """Mean year for totals and counts; worst of any year for peaks."""
    if len(ys) == 1:
        return ys[0]
    peak = lambda k: ("peak" in k) or ("max" in k) or k.startswith("worst_hour")  # noqa: E731
    worst_y = max(ys, key=lambda y: y["worst_hour_site_kw"])
    out: dict = {}
    for k, v in ys[0].items():
        if k in ("year", "hourly", "monthly", "loops"):
            continue
        if k.startswith("worst_hour"):
            out[k] = worst_y[k]
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            vals = [y[k] for y in ys]
            out[k] = max(vals) if peak(k) else sum(vals) / len(vals)
    out["worst_hour_year"] = worst_y["year"]
    out["pue"] = sum(y["site_mwh"] for y in ys) / sum(y["it_mwh"] for y in ys)
    out["loops"] = {}
    for lid in ys[0]["loops"]:
        out["loops"][lid] = {k: (max if peak(k) else (lambda xs: sum(xs) / len(xs)))([y["loops"][lid][k] for y in ys])
                             for k in ys[0]["loops"][lid]}
    out["monthly"] = [{"site_mwh": sum(y["monthly"][m]["site_mwh"] for y in ys) / len(ys),
                       "water_kl": sum(y["monthly"][m]["water_kl"] for y in ys) / len(ys),
                       "comp_hours": {lid: sum(y["monthly"][m]["comp_hours"][lid] for y in ys) / len(ys)
                                      for lid in ys[0]["loops"]},
                       "pad_hours": {lid: sum(y["monthly"][m]["pad_hours"][lid] for y in ys) / len(ys)
                                     for lid in ys[0]["loops"]}} for m in range(12)]
    out["year"] = f"mean of {len(ys)} years"
    return out


def run(sf: SiteFile, hourly: bool = False, clim: Climate | None = None) -> dict:
    c = clim or load_climate(sf)
    s = Site(sf)
    report = climate_mod.check(c, s.design_db, s.design_wb, s.design_source)
    errors = [f for f in report["qa"] if f["severity"] == "error"]
    if errors:
        raise ClimateError("climate fails QA: " + "; ".join(f"{f['code']}: {f['message']}" for f in errors))
    sizing = size(sf, s)
    years = [run_year(s, y, hourly) for y in c.years()]
    a = _combine(years)
    water_cost = a["water_ml"] * 1000 * s.price_kl if s.price_kl is not None else None
    summary = {
        "site": s.id, "name": s.name, "climate": c.meta.source or c.source, "years": len(years),
        "it_kw": s.it_kw,
        "units": {lid: {k: v.get(k) for k in ("unit_type", "model", "duty", "installed", "loading_at_n",
                                              "unit_capacity_kw", "air_on_c", "margin_to_rating_ambient_k",
                                              "peak_duty_kw", "recharge_uplift_kw", "not_sized") if k in v}
                  for lid, v in sizing["loops"].items()},
        "design_point": {k: sizing["design_point"][k] for k in ("basis", "site_kw", "pue", "site_kw_steady",
                                                                "pue_steady", "recharge_uplift_kw",
                                                                "site_kw_recharge_increment")},
        "worst_hour": {"basis": "highest site kW of the climate run", "site_kw": a["worst_hour_site_kw"],
                       "pue": a["worst_hour_pue"], "hour": a["worst_hour"], "t_db_c": a["worst_hour_t_db_c"],
                       "t_wb_c": a["worst_hour_t_wb_c"], "year": a.get("worst_hour_year", a["year"])},
        "annual": {"site_mwh": a["site_mwh"], "it_mwh": a["it_mwh"], "overhead_mwh": a["overhead_mwh"],
                   "pue": a["pue"], "comp_mwh": a["comp_mwh"], "free_cooling_hours": a["free_cooling_hours"]},
        "water": {"ml_per_year": a["water_ml"], "peak_day_kl": a["water_peak_day_kl"],
                  "peak_hour_kl": a["water_peak_hour_kl"], "wue_l_per_kwh": a["wue_l_per_kwh"]},
        "loops": a["loops"],
    }
    if s.price_mwh is not None:
        summary["annual"]["energy_cost"] = a["site_mwh"] * s.price_mwh
        summary["annual"]["overhead_energy_cost"] = a["overhead_mwh"] * s.price_mwh
    if water_cost is not None:
        summary["annual"]["water_cost"] = water_cost
    if s.firm_kw:
        summary["supply"] = {"firm_kw": s.firm_kw, "design_point_over_firm": sizing["design_point"]["site_kw"] / s.firm_kw,
                             "worst_hour_over_firm": a["worst_hour_site_kw"] / s.firm_kw}
    resid = max(y["balance_max_residual_w"] for y in years)
    shares = s.shares_sum()
    warnings = list(report["warnings"])
    if abs(shares - 1.0) > 1e-3:
        warnings.append(f"loop shares of IT sum to {shares:.4f}, not 1: some IT heat is not rejected by any loop")
    used = sorted(sf.used.values(), key=lambda p: p.path)
    result = {
        "summary": summary,
        "years": [{k: y[k] for k in ("year",) + SPREAD_KEYS} for y in years],
        "monthly": a["monthly"],
        "sizing": sizing,
        "assumptions": {
            "used": [p.as_dict() for p in used] + [c_.as_dict() for c_ in CONSTANTS.values()],
            "grade_L_used": [p.path for p in used if p.grade == "L"],
            "overrides": sf.overrides,
            "pending_unused": [{"path": p, "pending": n} for p, n in sf.pending()],
        },
        "checks": {
            "energy_balance": {"max_residual_w": resid, "tolerance_w": BALANCE_TOL_KW * 1000,
                               "pass": resid <= BALANCE_TOL_KW * 1000},
            "null_used": False,
            "loop_shares_sum": shares,
            "climate": report,
            "warnings": warnings,
        },
    }
    if len(years) > 1:
        result["spread"] = {k: {"min": min(y[k] for y in years), "median": median(y[k] for y in years),
                                "max": max(y[k] for y in years)} for k in SPREAD_KEYS}
    if hourly:
        result["hourly"] = [r for y in years for r in y["hourly"]]
    return result


def get(result: dict, path: str):
    """A value from a result by dotted path (used by golden cases and the CLI)."""
    node = result
    for part in path.split("."):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node
