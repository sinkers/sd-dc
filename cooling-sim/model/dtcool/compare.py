"""Compare heat-rejection technologies across climates.

    python3 -m dtcool compare <site|brief> [--options M,A,W] [--climates singapore,phoenix] [-o out/compare]

For every option in `data/technologies.json` and every climate in the climates
directory (tools/fetch_isd.py writes them), the site's liquid (CDU) loop and air
(fan wall) loop get the option's units, the site takes the climate, its
altitude, and design dry and wet bulb from the data (the highest dry bulb and
the highest wet bulb of the years, graded M), and the engine runs every year.

The result is one row per option and climate: annual PUE (mean year), design
point and worst-hour PUE, compressor hours and energy, water (WUE, ML per
year, peak day), hours the liquid loop's supply is over target or over its
limit, and unit counts. Everything else about the site (IT load, loop
temperatures, parasitics, electrical losses) is held, so the rows differ only
in technology and weather.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from . import climate as climate_mod
from . import engine
from .params import load_data

DATA = Path(__file__).resolve().parent / "data" / "technologies.json"
CLIMATES = Path(__file__).resolve().parents[2] / "climates"


def technologies(path=DATA) -> dict:
    return json.loads(Path(path).read_text())


def stations(directory=CLIMATES) -> list[dict]:
    cfg = json.loads((Path(directory) / "stations.json").read_text())
    return [s for s in cfg["stations"] if (Path(directory) / f"{s['id']}.csv.gz").exists()]


def roles(data: dict) -> dict[str, str]:
    """Loop id -> "liquid" or "air": the loop whose role names CDUs is liquid, else the larger share."""
    loops = data["loops"]
    liquid = next((lp["id"] for lp in loops if "cdu" in lp.get("role", "").lower()), None)
    if liquid is None:
        liquid = max(loops, key=lambda lp: lp["heat"]["share_of_it"]["v"])["id"]
    return {lp["id"]: ("liquid" if lp["id"] == liquid else "air") for lp in loops}


def apply_option(data: dict, option: dict, blocks: dict) -> dict:
    d = copy.deepcopy(data)
    for k, v in blocks.items():
        d.setdefault(k, copy.deepcopy(v))
    r = roles(d)
    for lp in d["loops"]:
        units = copy.deepcopy(option[r[lp["id"]]])
        units["redundancy"] = lp["units"].get("redundancy", units.get("redundancy"))
        units.setdefault("model", f"option {option['id']}: {units['type']}")
        lp["units"] = units
    return d


def apply_climate(data: dict, c: climate_mod.Climate) -> dict:
    d = copy.deepcopy(data)
    st = c.station
    dp = climate_mod.design_points(c)
    src = f"{st['source']}, {st['station']}, {st['years'][0]}-{st['years'][-1]}"
    d["site"]["altitude_m"] = {"v": st["elevation_m"], "source": f"station elevation, {src}", "grade": "M"}
    d["climate"] = {"file": f"{st['id']}.csv.gz", "source": src, "grade": "M",
                    "design_db_c": {"v": dp["extreme_db_c"], "source": f"highest dry bulb of the years, {src}",
                                    "grade": "M"},
                    "design_wb_c": {"v": dp["extreme_wb_c"], "source": f"highest wet bulb of the years, {src}",
                                    "grade": "M"}}
    return d


def row(option: dict, st: dict, r: dict, liquid: str) -> dict:
    s = r["summary"]
    sizing = r["sizing"]["loops"]
    lq = s["loops"][liquid]
    return {
        "option": option["id"], "climate": st["id"], "climate_name": st["name"], "koppen": st["koppen"],
        "pue": s["annual"]["pue"], "pue_design": s["design_point"]["pue_steady"],
        "pue_worst_hour": s["worst_hour"]["pue"], "site_mwh": s["annual"]["site_mwh"],
        "overhead_mwh": s["annual"]["overhead_mwh"], "comp_mwh": s["annual"]["comp_mwh"],
        "free_cooling_hours": s["annual"]["free_cooling_hours"],
        "comp_hours": {lid: v["comp_hours"] for lid, v in s["loops"].items()},
        "wue_l_per_kwh": s["water"]["wue_l_per_kwh"], "water_ml": s["water"]["ml_per_year"],
        "water_peak_day_kl": s["water"]["peak_day_kl"],
        "liquid_hours_over_target": lq["hours_over_target"], "liquid_hours_over_limit": lq["hours_over_limit"],
        "liquid_t_supply_max_c": lq["t_supply_max_c"],
        "units": {lid: {k: v.get(k) for k in ("unit_type", "duty", "installed", "not_sized")} for lid, v in s["units"].items()},
        "design_db_c": r["sizing"]["design_db_c"], "design_wb_c": r["sizing"]["design_wb_c"],
        "worst_hour_site_kw": s["worst_hour"]["site_kw"],
        "years": s["years"], "energy_balance_pass": r["checks"]["energy_balance"]["pass"],
        "sizing_loops": {lid: {k: v.get(k) for k in ("air_on_c", "duty", "installed", "loading_at_n")}
                         for lid, v in sizing.items()},
    }


def compare(sf_data: dict, directory=None, options: list[str] | None = None, climates: list[str] | None = None,
            climates_dir=CLIMATES, progress=None) -> dict:
    tech = technologies()
    opts = [o for o in tech["options"] if not options or o["id"] in options]
    sts = [s for s in stations(climates_dir) if not climates or s["id"] in climates]
    rows, cl_out = [], []
    liquid = next(lid for lid, role in roles(sf_data).items() if role == "liquid")
    for st in sts:
        c = climate_mod.load_station(climates_dir, st["id"])
        dp = climate_mod.design_points(c)
        cl_out.append({**{k: st[k] for k in ("id", "name", "koppen", "zone")},
                       "station": c.station["station"], "elevation_m": c.station["elevation_m"],
                       "years": c.station["years"], "gaps_filled_h": c.station["gaps_filled_h"],
                       "mean_db_c": sum(c.t_db) / len(c), "mean_wb_c": sum(c.t_wb) / len(c),
                       "design_points": dp})
        base = apply_climate(sf_data, c)
        for o in opts:
            sf = load_data(apply_option(base, o, tech["blocks"]), directory)
            r = engine.run(sf, clim=c)
            rows.append(row(o, st, r, liquid))
            if progress:
                progress(rows[-1])
    return {"site": sf_data.get("site", {}).get("id"), "it_kw": sf_data["it"]["kw"]["v"],
            "loops": [{"id": lp["id"], "role": lp.get("role", ""), "share_of_it": lp["heat"]["share_of_it"]["v"],
                       "t_supply_c": lp["t_supply_c"]["v"], "t_return_c": lp["t_return_c"]["v"],
                       "t_supply_limit_c": lp.get("t_supply_limit_c", {}).get("v")} for lp in sf_data["loops"]],
            "options": [{k: o[k] for k in ("id", "name", "note")} for o in opts],
            "climates": cl_out, "rows": rows}
