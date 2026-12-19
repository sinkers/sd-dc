"""Dry (fluid) cooler, the reference options model's formulation.

Sized to hold the supply at full airflow when air <= supply - dc_approach (the
design air temperature). Below that the fans slow: the coil at full airflow
would reject Q (return - air) / (return - design air), airflow
x = (Q / that)^(1 / ua_exp), fan power dc_fan_spec x Q x max(fan_floor, x^3).
Above it the fans run flat out and the supply floats to air + dc_approach; the
loop reports those hours as over target, and over its hard limit when one is set.

Capacity for sizing uses the same coil relation: rated_kw is one unit at full
airflow with air at the design temperature, and at another air temperature it
scales by (return - air) / (return - design air). That holds the supply only
up to the design air temperature; above it the supply floats.
"""

from __future__ import annotations

from .base import Unit, UnitHour


class DryCooler(Unit):
    def __init__(self, *, dc_approach: float, dc_fan_spec: float, fan_floor: float, ua_exp: float,
                 rated_kw: float | None = None):
        self.approach, self.fan_spec, self.fan_floor, self.ua_exp = dc_approach, dc_fan_spec, fan_floor, ua_exp
        self.rated_kw = rated_kw

    def full_free(self, t_air, t_sup, t_ret) -> bool:
        return t_air <= t_sup - self.approach

    def hour_at_air(self, q_kw, t_sup, t_ret, t_air) -> UnitHour:
        if q_kw <= 0.0:
            return UnitHour(0.0, 0.0, 1.0, "off", 0.0, t_sup, t_air, 0.0)
        t_design_air = t_sup - self.approach
        fan_full = self.fan_spec * q_kw
        if t_air <= t_design_air:
            ratio = (t_ret - t_air) / (t_ret - t_design_air)
            x = min(1.0, (1.0 / ratio) ** (1.0 / self.ua_exp))
            return UnitHour(0.0, fan_full * max(self.fan_floor, x ** 3), 1.0, "free", x, t_sup, t_air,
                            heat_rejected_kw=q_kw)
        return UnitHour(0.0, fan_full, 1.0, "free", 1.0, t_air + self.approach, t_air, heat_rejected_kw=q_kw)

    def capacity_kw(self, t_air_on, t_sup, t_ret) -> float:
        if self.rated_kw is None:
            raise ValueError("sizing needs rated_kw")
        t_design_air = t_sup - self.approach
        return max(0.0, self.rated_kw * (t_ret - t_air_on) / (t_ret - t_design_air))
