"""Closed-circuit evaporative fluid cooler (hybrid): a coil that runs dry while
the dry bulb allows and sprays water over it when it does not. No compressor;
when even the wet coil cannot hold the supply, the supply floats.

Dry, when dry bulb <= supply - dry_approach_k: full airflow would reject
Q (return - db) / (return - (supply - dry_approach)); airflow
x = (Q / that)^(1 / ua_exp); fans dc by the cube law with fan_floor; no water.

Wet otherwise: water leaves at wet bulb + wet_approach_k at full airflow.
- wet bulb <= supply - wet_approach: the fans slow as above, on the wet bulb.
- above it: fans flat out, the supply floats to wet bulb + wet_approach; the
  loop reports the hours over target and over its limit.
Spray pumps spray_pump_spec x Q while wet (auxiliary power); water by
`evaporative.water_l` on the loop range.

Capacity for sizing: rated_kw is one unit wet at full airflow with the wet bulb
at supply - wet_approach, scaled by (return - wb) / (return - that wet bulb).
"""

from __future__ import annotations

from .base import Unit, UnitHour, airflow_for, fan_power
from .evaporative import water_l


class EvapFluidCooler(Unit):
    basis = "wb"

    def __init__(self, *, dry_approach_k: float, wet_approach_k: float, fan_spec: float, spray_pump_spec: float,
                 fan_floor: float, ua_exp: float, latent_fraction: float, cycles: float, drift_fraction: float,
                 rated_kw: float | None = None):
        self.dry, self.wet = dry_approach_k, wet_approach_k
        self.fan_spec, self.spray_spec, self.fan_floor, self.ua_exp = fan_spec, spray_pump_spec, fan_floor, ua_exp
        self.latent, self.cycles, self.drift = latent_fraction, cycles, drift_fraction
        self.rated_kw = rated_kw

    def full_free(self, t_air, t_sup, t_ret) -> bool:
        return t_air <= t_sup - self.wet

    def hour(self, q_kw, t_sup, t_ret, t_db, t_wb) -> UnitHour:
        if q_kw <= 0.0:
            return UnitHour(0.0, 0.0, 1.0, "off", 0.0, t_sup, t_wb, 0.0)
        full = self.fan_spec * q_kw
        if t_db <= t_sup - self.dry:
            x = airflow_for((t_ret - t_db) / (t_ret - (t_sup - self.dry)), self.ua_exp)
            return UnitHour(0.0, fan_power(full, x, self.fan_floor), 1.0, "free", x, t_sup, t_db,
                            heat_rejected_kw=q_kw)
        water = water_l(q_kw, self.latent, self.cycles, self.drift, t_ret - t_sup)
        spray = self.spray_spec * q_kw
        if t_wb <= t_sup - self.wet:
            x = airflow_for((t_ret - t_wb) / (t_ret - (t_sup - self.wet)), self.ua_exp)
            return UnitHour(0.0, fan_power(full, x, self.fan_floor), 1.0, "free", x, t_sup, t_wb,
                            heat_rejected_kw=q_kw, pads_on=True, water_l=water, aux_kw=spray)
        return UnitHour(0.0, full, 1.0, "free", 1.0, t_wb + self.wet, t_wb, heat_rejected_kw=q_kw,
                        pads_on=True, water_l=water, aux_kw=spray)

    def hour_at_air(self, q_kw, t_sup, t_ret, t_air) -> UnitHour:
        # Without a dry bulb the coil is taken as wet throughout.
        return self.hour(q_kw, t_sup, t_ret, float("inf"), t_air)

    def capacity_kw(self, t_air_on, t_sup, t_ret) -> float:
        if self.rated_kw is None:
            raise ValueError("sizing needs rated_kw")
        wb_design = t_sup - self.wet
        return max(0.0, self.rated_kw * (t_ret - t_air_on) / (t_ret - wb_design))
