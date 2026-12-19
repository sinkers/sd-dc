"""Heat-rejection unit models, one file per technology, behind `base.Unit`.

`REGISTRY` maps a site file's `units.type` to its class, the site-level block a
unit's parameters fall back to, and which parameters it needs. A new technology
is one file and one entry here; `loop.Loop` builds any of them the same way.
"""

from __future__ import annotations

from dataclasses import dataclass

from .adiabatic import Adiabatic
from .air_chiller import AirCooledChiller
from .base import Unit, UnitHour
from .dry_cooler import DryCooler
from .evap_cooler import EvapFluidCooler
from .fc_chiller import FreeCoolingChiller
from .water_cooled import WaterCooledChiller


@dataclass(frozen=True)
class UnitType:
    cls: type
    block: str                         # site-level block of technology constants
    nums: tuple[str, ...]              # required numbers
    opt: tuple[str, ...] = ()          # optional numbers (absent = not applied)
    texts: tuple[str, ...] = ()        # required strings
    flags: tuple[str, ...] = ()        # required booleans
    label: str = ""


CHILLER = ("eta_carnot", "t_lift_evap", "t_lift_cond", "cop_min", "cop_max")
EVAP = ("latent_fraction", "cycles", "drift_fraction")

REGISTRY: dict[str, UnitType] = {
    "fc_chiller": UnitType(
        FreeCoolingChiller, "approach_band",
        ("fc_approach_full", "fc_approach_zero") + CHILLER + ("chiller_fan_spec", "fan_floor", "ua_exp"),
        ("rated_kw", "rating_ambient_c", "derate_per_k"), texts=("formulation",),
        label="air-cooled free-cooling chiller"),
    "dry_cooler": UnitType(
        DryCooler, "dry_cooler", ("dc_approach", "dc_fan_spec", "fan_floor", "ua_exp"), ("rated_kw",),
        label="dry cooler"),
    "air_chiller": UnitType(
        AirCooledChiller, "air_chiller", CHILLER + ("chiller_fan_spec",),
        ("rated_kw", "rating_ambient_c", "derate_per_k"), label="air-cooled chiller, no free cooling"),
    "water_cooled_chiller": UnitType(
        WaterCooledChiller, "water_cooled",
        ("tower_approach_k", "wse_approach_k", "cond_range_k", "min_condenser_c") + CHILLER
        + ("tower_fan_spec", "cw_pump_spec", "fan_floor", "ua_exp") + EVAP,
        ("rated_kw", "rating_wb_c", "derate_per_k"), flags=("economiser",),
        label="water-cooled chiller with cooling towers"),
    "evap_fluid_cooler": UnitType(
        EvapFluidCooler, "evap_cooler",
        ("dry_approach_k", "wet_approach_k", "fan_spec", "spray_pump_spec", "fan_floor", "ua_exp") + EVAP,
        ("rated_kw",), label="closed-circuit evaporative fluid cooler"),
}


def build(unit_type: str, u) -> Unit:
    """Build a unit from a loop's `units` node (its fallback is the site-level block)."""
    if unit_type not in REGISTRY:
        raise ValueError(f"unknown unit type {unit_type!r}; known: {', '.join(REGISTRY)}")
    t = REGISTRY[unit_type]
    kw = {k: u.num(k) for k in t.nums}
    kw.update({k: u.num_opt(k) for k in t.opt})
    kw.update({k: u.text(k) for k in t.texts})
    kw.update({k: u.flag(k) for k in t.flags})
    return t.cls(**kw)


__all__ = ["Adiabatic", "AirCooledChiller", "DryCooler", "EvapFluidCooler", "FreeCoolingChiller", "REGISTRY",
           "Unit", "UnitHour", "UnitType", "WaterCooledChiller", "build"]
