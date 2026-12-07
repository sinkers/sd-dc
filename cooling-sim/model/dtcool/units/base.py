"""The unit interface.

A unit model describes the whole bank of duty units on one loop for one hour.
`hour()` takes the loop heat and temperatures and the outdoor dry and wet bulb;
air-cooled units use the dry bulb as the air on the coil, and the adiabatic
wrapper (`adiabatic.Adiabatic`) lowers it first. `capacity_kw()` is one unit's
capacity at an air-on temperature, for sizing.
"""

from __future__ import annotations

from dataclasses import dataclass

MODES = ("free", "mixed", "mechanical", "off")


@dataclass
class UnitHour:
    comp_kw: float
    fan_kw: float
    free_fraction: float
    mode: str
    airflow_fraction: float
    t_supply_achieved_c: float
    air_on_c: float
    heat_rejected_kw: float = 0.0   # loop heat + compressor input, as the unit rejects it
    pads_on: bool = False
    water_l: float = 0.0            # litres drawn this hour


class Unit:
    """Base class. Subclasses implement `hour_at_air` and `capacity_kw`."""

    rated_kw: float | None = None

    def hour(self, q_kw: float, t_sup: float, t_ret: float, t_db: float, t_wb: float) -> UnitHour:
        return self.hour_at_air(q_kw, t_sup, t_ret, t_db)

    def hour_at_air(self, q_kw: float, t_sup: float, t_ret: float, t_air: float) -> UnitHour:
        raise NotImplementedError

    def capacity_kw(self, t_air_on: float, t_sup: float, t_ret: float) -> float:
        raise NotImplementedError

    def full_free(self, t_air: float, t_sup: float, t_ret: float) -> bool:
        """Whether the unit holds the supply with no compressor and fans below full speed
        is possible at this air temperature (the E1 pad rule asks this)."""
        raise NotImplementedError


def derated(rated_kw: float, derate_per_k: float, rating_ambient_c: float, t_air_on: float) -> float:
    """Linear derate above the rating ambient (grade L until vendor curves exist)."""
    return rated_kw * (1.0 - derate_per_k * max(0.0, t_air_on - rating_ambient_c))
