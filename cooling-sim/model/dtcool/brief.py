"""Brief (`sd-dc/brief@1`, see reference-sites/) to a cooling-sim site file.

What the brief states becomes a value graded H with source "brief <id>: <key>";
what is derived from it (liquid share, firm supply in kW) is graded M with the
derivation as its source. Everything the brief leaves to the tools (unit
ratings, coefficients, efficiencies, tariffs) comes from `DEFAULTS` below,
graded L, and is listed in the site file's `_converter` note so a reader sees
every number that was chosen rather than given.

    python3 -m dtcool brief reference-sites/rs-50.brief.json -o out/rs-50   # writes site.json
    python3 -m dtcool run reference-sites/rs-50.brief.json                  # converts in memory

Rules (all recorded in the output):

- Loops: `cooling.loops`, in order. Liquid heat (sum of rack kW x count x
  liquid_fraction over every hall, over total rack kW) goes to the loop whose
  role mentions "CDU" (else the first loop); the rest to the other loop. One
  loop takes all of it.
- Technology: `cooling.rejection_preference`, first clause before ";" (later
  clauses such as "evaluate dry coolers" are noted for a comparison run).
  "<technology> on <loop id>" assigns per loop; a bare technology applies to
  every loop not named.
- Adiabatic: when `adiabatic_allowed`, every loop gets pads; free-cooling
  chillers run E2 (pads above the rating ambient), dry coolers run E1 (pads
  whenever dry air cannot hold the supply). Otherwise pads are off.
- Redundancy: "N+k" gives n_plus k ("per building" is noted; the site is sized
  as one bank).
- Storage: ride-through = power.ups_ride_through_min (the thermal store is
  assumed to cover the same outage, M); recharge 30 min (L).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_SRC = "brief converter default (value of the reference options model); not from the brief"

# Every value the converter supplies that the brief does not. One place, all L.
DEFAULTS: dict[str, float] = {
    # free-cooling chiller, approach_band (site-wide block)
    "approach_band.fc_approach_full": 5.0,
    "approach_band.fc_approach_zero": 2.0,
    "approach_band.eta_carnot": 0.464,
    "approach_band.t_lift_evap": 4.0,
    "approach_band.t_lift_cond": 12.0,
    "approach_band.cop_min": 2.0,
    "approach_band.chiller_fan_spec": 0.02,
    "approach_band.fan_floor": 0.1,
    "approach_band.ua_exp": 0.8,
    # dry cooler (site-wide block)
    "dry_cooler.dc_approach": 6.0,
    "dry_cooler.dc_fan_spec": 0.02,
    "dry_cooler.fan_floor": 0.1,
    "dry_cooler.ua_exp": 0.8,
    # adiabatic (site-wide block)
    "adiabatic.air_dT_design": 10.0,
    # per unit
    "unit.fc_chiller.liquid.rated_kw": 1700.0,
    "unit.fc_chiller.liquid.rating_ambient_c": 35.0,
    "unit.fc_chiller.liquid.cop_max": 8.0,
    "unit.fc_chiller.air.rated_kw": 1000.0,
    "unit.fc_chiller.air.rating_ambient_c": 38.0,
    "unit.fc_chiller.air.cop_max": 7.0,
    "unit.fc_chiller.derate_per_k": 0.02,
    "unit.dry_cooler.rated_kw": 1500.0,
    "unit.adiabatic.effectiveness": 0.75,
    "unit.adiabatic.max_drop_k": 11.1,
    "unit.adiabatic.overspray": 1.25,
    # loop heat from parasitics, and parasitic power
    "loop.liquid.extra_fraction_of_it": 0.01,
    "loop.air.extra_fraction_of_share": 0.08,
    "loop.liquid.pump_kw_per_kw": 0.02,
    "loop.air.pump_kw_per_kw": 0.015,
    "loop.air.terminal_fan_kw_per_kw": 0.08,
    "storage.recharge_min": 30.0,
    # electrical and tariffs
    "electrical.ups_eff": 0.965,
    "electrical.mech_ups_eff": 0.97,
    "electrical.tx_eff": 0.992,
    "electrical.house_fraction_of_it": 0.008,
    "supply.power_factor": 0.95,
    "tariffs.energy_per_mwh": 150.0,
    "tariffs.water_per_kl": 4.0,
}

TECH = {"free-cooling chiller": "fc_chiller", "free cooling chiller": "fc_chiller", "chiller": "fc_chiller",
        "dry cooler": "dry_cooler", "fluid cooler": "dry_cooler"}


def _tech(text: str) -> str | None:
    t = text.lower()
    for k, v in TECH.items():
        if k in t:
            return v
    return None


def parse_preference(pref: str, loop_ids: list[str]) -> tuple[dict[str, str], str]:
    """Technology per loop id, and the text after the first clause (noted, not used)."""
    first, _, rest = pref.partition(";")
    per: dict[str, str] = {}
    default = None
    for part in first.split(","):
        m = re.search(r"\bon\s+([A-Za-z0-9_-]+)\s*$", part.strip())
        tech = _tech(part)
        if tech is None:
            raise ValueError(f"rejection_preference: no known technology in {part.strip()!r}")
        if m and m.group(1) in loop_ids:
            per[m.group(1)] = tech
        else:
            default = tech
    for lid in loop_ids:
        if lid not in per:
            if default is None:
                raise ValueError(f"rejection_preference names no technology for loop {lid}")
            per[lid] = default
    return per, rest.strip()


def convert(brief: dict) -> dict:
    bid = brief["id"]
    used: list[str] = []
    notes: list[str] = []

    def given(x, key, grade="H"):
        return {"v": x, "source": f"brief {bid}: {key}", "grade": grade}

    def derived(x, how):
        return {"v": x, "source": f"derived from brief {bid}: {how}", "grade": "M"}

    def dflt(key, note=""):
        used.append(f"{key} = {DEFAULTS[key]}")
        d = {"v": DEFAULTS[key], "source": DEFAULT_SRC, "grade": "L"}
        if note:
            d["note"] = note
        return d

    it_kw = float(brief["it"]["total_kw"])
    rack_kw = liquid_kw = 0.0
    for hall in brief["it"]["halls"]:
        for r in hall["racks"]:
            kw = r["kw"] * r["count"]
            rack_kw += kw
            liquid_kw += kw * r.get("liquid_fraction", 0.0)
    if abs(rack_kw - it_kw) > 0.005 * it_kw:
        notes.append(f"rack schedule sums to {rack_kw:.0f} kW against it.total_kw {it_kw:.0f} kW; "
                     "shares are taken from the rack schedule")
    share_liq = liquid_kw / rack_kw

    cool = brief["cooling"]
    loops_in = cool["loops"]
    ids = [lp["id"] for lp in loops_in]
    techs, later = parse_preference(cool["rejection_preference"], ids)
    if later:
        notes.append(f"rejection_preference also says {later!r}: run it as a comparison, not converted")
    if len(loops_in) == 1:
        kinds = {ids[0]: "liquid"}
    else:
        liq = next((lp["id"] for lp in loops_in if "cdu" in lp.get("role", "").lower()), ids[0])
        kinds = {lid: ("liquid" if lid == liq else "air") for lid in ids}
        if len(loops_in) > 2:
            raise ValueError("the converter handles one or two loops; write the site file by hand for more")
    red = cool.get("redundancy", "N+1")
    m = re.match(r"\s*N\s*\+\s*(\d+)", red)
    if not m:
        raise ValueError(f"redundancy {red!r}: only N+k is converted")
    n_plus = int(m.group(1))
    if red.strip() != m.group(0).strip():
        notes.append(f"redundancy {red!r}: sized as one bank per loop, N+{n_plus}")
    adi_ok = bool(cool.get("adiabatic_allowed"))
    ride = brief.get("power", {}).get("ups_ride_through_min")

    loops = []
    for lp in loops_in:
        lid, kind, tech = lp["id"], kinds[lp["id"]], techs[lp["id"]]
        share = 1.0 if len(loops_in) == 1 else (share_liq if kind == "liquid" else 1.0 - share_liq)
        heat = {"share_of_it": derived(round(share, 6),
                                       f"{'liquid' if kind == 'liquid' else 'air'} fraction of rack kW "
                                       f"(sum kW x count x liquid_fraction)")}
        if kind == "liquid":
            heat["extra_fraction_of_it"] = dflt("loop.liquid.extra_fraction_of_it", "CDU and secondary pumps")
        else:
            heat["extra_fraction_of_share"] = dflt("loop.air.extra_fraction_of_share", "fan wall fans")
        units: dict = {"type": tech}
        if tech == "fc_chiller":
            units.update(formulation="approach_band", model=f"generic free-cooling chiller ({kind} loop)",
                         rated_kw=dflt(f"unit.fc_chiller.{kind}.rated_kw"),
                         rating_ambient_c=dflt(f"unit.fc_chiller.{kind}.rating_ambient_c"),
                         derate_per_k=dflt("unit.fc_chiller.derate_per_k"),
                         cop_max=dflt(f"unit.fc_chiller.{kind}.cop_max"))
        else:
            units.update(model="generic dry cooler", rated_kw=dflt("unit.dry_cooler.rated_kw",
                                                                    "at full airflow, air at supply - approach"))
        if adi_ok:
            ad = {"enabled": True, "strategy": "E2" if tech == "fc_chiller" else "E1",
                  "effectiveness": dflt("unit.adiabatic.effectiveness"),
                  "max_drop_k": dflt("unit.adiabatic.max_drop_k"),
                  "overspray": dflt("unit.adiabatic.overspray")}
            if tech == "fc_chiller":
                ra = units["rating_ambient_c"]["v"]
                ad["switch_on_db_c"] = {"v": ra, "source": "converter rule: pads on above the rating ambient",
                                        "grade": "L"}
            units["adiabatic"] = ad
        else:
            units["adiabatic"] = {"enabled": False}
        units["redundancy"] = {"n_plus": given(n_plus, "cooling.redundancy")}
        out = {"id": lid, "role": lp.get("role", ""), "heat": heat,
               "t_supply_c": given(lp["t_supply_c"], f"cooling.loops.{lid}.t_supply_c"),
               "t_return_c": given(lp["t_return_c"], f"cooling.loops.{lid}.t_return_c"),
               "units": units}
        if ride is not None:
            out["storage"] = {"ride_through_min": {"v": ride, "source": f"brief {bid}: power.ups_ride_through_min "
                                                   "(thermal store assumed to cover the UPS ride-through)",
                                                   "grade": "M"},
                              "recharge_min": dflt("storage.recharge_min")}
        para = {"pump_kw_per_kw": dflt(f"loop.{kind}.pump_kw_per_kw")}
        if kind == "air":
            para["terminal_fan_kw_per_kw"] = dflt("loop.air.terminal_fan_kw_per_kw")
        out["parasitics"] = para
        loops.append(out)

    def block(prefix):
        return {k.split(".", 1)[1]: dflt(k) for k in DEFAULTS if k.startswith(prefix + ".")}

    clim = brief["climate"]
    site = {
        "schema_version": 1,
        "_note": f"Generated from {bid}.brief.json by dtcool.brief; regenerate rather than edit.",
        "site": {"id": bid, "name": brief.get("name", bid)},
        "climate": {"synthetic": clim, "source": f"brief {bid}: climate ({clim.get('model')}, seed {clim.get('seed')})",
                    "grade": "H",
                    "design_db_c": given(clim["design_db_c"], "climate.design_db_c"),
                    "design_wb_c": given(clim["design_wb_c"], "climate.design_wb_c")},
        "it": {"kw": given(it_kw, "it.total_kw"), "profile": "flat"},
        "loops": loops,
        "approach_band": block("approach_band"),
        "dry_cooler": block("dry_cooler"),
        "adiabatic": block("adiabatic"),
        "electrical": {"ups_eff": dflt("electrical.ups_eff"), "mech_ups_eff": dflt("electrical.mech_ups_eff"),
                       "tx_eff": dflt("electrical.tx_eff"),
                       "house_kw": {"v": round(DEFAULTS["electrical.house_fraction_of_it"] * it_kw, 1),
                                    "source": f"{DEFAULT_SRC}: {DEFAULTS['electrical.house_fraction_of_it']} x IT",
                                    "grade": "L"}},
        "tariffs": {"energy_per_mwh": dflt("tariffs.energy_per_mwh"), "water_per_kl": dflt("tariffs.water_per_kl")},
    }
    used.append(f"electrical.house_fraction_of_it = {DEFAULTS['electrical.house_fraction_of_it']}")
    if "altitude_m" in brief.get("site", {}):
        site["site"]["altitude_m"] = given(brief["site"]["altitude_m"], "site.altitude_m")
    g = brief.get("grid", {})
    if g.get("firm_supply_mva") is not None:
        used.append(f"supply.power_factor = {DEFAULTS['supply.power_factor']}")
        site["supply"] = {"firm_kw": {"v": g["firm_supply_mva"] * 1000 * DEFAULTS["supply.power_factor"],
                                      "source": f"brief {bid}: grid.firm_supply_mva x power factor "
                                                f"{DEFAULTS['supply.power_factor']} (L)", "grade": "M"}}
    site["_converter"] = {"defaults_used": sorted(set(used)), "notes": notes}
    return site


def load_brief(path) -> dict:
    with open(path) as fh:
        return json.load(fh)


def write_site(brief_path, out_dir) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    p = out / "site.json"
    p.write_text(json.dumps(convert(load_brief(brief_path)), indent=1) + "\n")
    return p
