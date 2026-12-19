"""Site file schema, version 1: the structure `params.validate` enforces.

Every numeric value is a leaf ``{"v": number|null, "source": str, "grade": H|M|C|L}``
(plus ``pending`` when null, optional ``note``). Structure:

    schema_version            1
    site                      id (str), name (str), altitude_m (leaf, optional)
    climate                   file (str) or synthetic {synthetic-v1 block}, source (str), grade, design_db_c, design_wb_c (leaves)
    it                        kw (leaf), profile ("flat")
    loops[]                   id, role,
                              heat: share_of_it, extra_fraction_of_it?, extra_fraction_of_share?
                              t_supply_c, t_return_c, t_supply_limit_c? (leaves)
                              units: type (fc_chiller | dry_cooler | air_chiller | water_cooled_chiller |
                                     evap_fluid_cooler; see units.REGISTRY), formulation (fc_chiller:
                                     approach_band), model (str), rated_kw?, rating_ambient_c?,
                                     derate_per_k?, technology constants (override the site block),
                                     economiser (water_cooled_chiller, true|false),
                                     adiabatic (air-cooled types only) {enabled, strategy E1|E2|off, effectiveness,
                                                max_drop_k?, switch_on_db_c (E2), overspray,
                                                water_basis?}
                                     redundancy {n_plus}
                              storage?: ride_through_min, recharge_min
                              parasitics?: pump_kw_per_kw, terminal_fan_kw_per_kw
    approach_band             site-wide constants for approach_band chillers
    dry_cooler                site-wide constants for dry coolers
    air_chiller, water_cooled, evap_cooler   site-wide constants for those types
    adiabatic                 site-wide constants for adiabatic pre-cooling (air_dT_design)
    electrical                ups_eff, mech_ups_eff, tx_eff, house_kw
    supply?                   firm_kw, flexible_kw
    tariffs?                  energy_per_mwh, water_per_kl

A key marked ? may be absent; absent means "not applied" (no storage, no
supply limit, no maximum pad drop), never a hidden default value.
"""

from __future__ import annotations

# Kept equal to units.REGISTRY (a test checks; importing it here would be circular).
UNIT_TYPES = ("fc_chiller", "dry_cooler", "air_chiller", "water_cooled_chiller", "evap_fluid_cooler")
WET_TYPES = ("water_cooled_chiller", "evap_fluid_cooler")
FORMULATIONS = ("approach_band", "ua_crossover")
STRATEGIES = ("E1", "E2", "off")
WATER_BASES = ("rejected_heat", "loop_heat_full_airflow")
PROFILES = ("flat",)


def _leaf(node) -> bool:
    return isinstance(node, dict) and "v" in node


def structure_errors(d: dict) -> list[str]:
    errs: list[str] = []

    def need_leaf(group: dict, key: str, path: str) -> None:
        if not isinstance(group, dict) or not _leaf(group.get(key)):
            errs.append(f"{path}.{key}: required value is missing")

    def need_str(group: dict, key: str, path: str, choices=None) -> None:
        v = group.get(key) if isinstance(group, dict) else None
        if not isinstance(v, str) or not v:
            errs.append(f"{path}.{key}: required text is missing")
        elif choices and v not in choices:
            errs.append(f"{path}.{key}: {v!r} is not one of {', '.join(choices)}")

    if d.get("schema_version") != 1:
        errs.append("schema_version: must be 1")
    site = d.get("site", {})
    need_str(site, "id", "site")
    clim = d.get("climate", {})
    if "synthetic" in clim:
        if not isinstance(clim["synthetic"], dict):
            errs.append("climate.synthetic: must be a synthetic-v1 parameter block")
    else:
        need_str(clim, "file", "climate")
    need_str(clim, "source", "climate")
    need_str(clim, "grade", "climate", ("H", "M", "C", "L"))
    need_leaf(clim, "design_db_c", "climate")
    need_leaf(clim, "design_wb_c", "climate")
    it = d.get("it", {})
    need_leaf(it, "kw", "it")
    need_str(it, "profile", "it", PROFILES)

    loops = d.get("loops")
    if not isinstance(loops, list) or not loops:
        errs.append("loops: at least one loop is required")
        loops = []
    seen = set()
    for i, lp in enumerate(loops):
        lid = lp.get("id") if isinstance(lp, dict) else None
        path = f"loops.{lid or f'#{i}'}"
        if not isinstance(lid, str) or not lid:
            errs.append(f"{path}.id: required text is missing")
        elif lid in seen:
            errs.append(f"{path}.id: duplicate loop id")
        seen.add(lid)
        if not isinstance(lp, dict):
            continue
        need_leaf(lp.get("heat", {}), "share_of_it", f"{path}.heat")
        need_leaf(lp, "t_supply_c", path)
        need_leaf(lp, "t_return_c", path)
        u = lp.get("units", {})
        need_str(u, "type", f"{path}.units", UNIT_TYPES)
        if u.get("type") == "fc_chiller":
            need_str(u, "formulation", f"{path}.units", FORMULATIONS)
        need_leaf(u.get("redundancy", {}), "n_plus", f"{path}.units.redundancy")
        ad = u.get("adiabatic")
        if ad is not None:
            if not isinstance(ad.get("enabled"), bool):
                errs.append(f"{path}.units.adiabatic.enabled: required true or false")
            if ad.get("enabled") and u.get("type") in WET_TYPES:
                errs.append(f"{path}.units.adiabatic: pads apply to air-cooled units, not {u.get('type')}")
            if ad.get("enabled"):
                need_str(ad, "strategy", f"{path}.units.adiabatic", STRATEGIES)
            if "water_basis" in ad:
                need_str(ad, "water_basis", f"{path}.units.adiabatic", WATER_BASES)
    el = d.get("electrical", {})
    for k in ("ups_eff", "mech_ups_eff", "tx_eff", "house_kw"):
        need_leaf(el, k, "electrical")
    return errs
