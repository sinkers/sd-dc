"""Air-cooled chiller with no free cooling: the compressor carries the whole load
every hour. The baseline the economiser options are measured against.

- COP = eta_carnot x Te / (Tc - Te), Te = supply - t_lift_evap,
  Tc = air + t_lift_cond (kelvin; the lift is floored at 1 K), clamped to
  [cop_min, cop_max]: the free-cooling chiller's compressor model.
- Condenser fans: chiller_fan_spec x Q at full speed. At a lower lift the fans
  could slow; holding them at full speed is conservative and matches the
  free-cooling chiller's mechanical mode.
- Capacity for sizing: linear derate above the rating ambient.
"""

from __future__ import annotations

from .base import Unit, UnitHour, carnot_cop, derated


class AirCooledChiller(Unit):
    def __init__(self, *, eta_carnot: float, t_lift_evap: float, t_lift_cond: float, cop_min: float,
                 cop_max: float, chiller_fan_spec: float, rated_kw: float | None = None,
                 rating_ambient_c: float | None = None, derate_per_k: float | None = None):
        self.eta, self.lift_e, self.lift_c = eta_carnot, t_lift_evap, t_lift_cond
        self.cop_min, self.cop_max, self.fan_spec = cop_min, cop_max, chiller_fan_spec
        self.rated_kw, self.rating_ambient_c, self.derate_per_k = rated_kw, rating_ambient_c, derate_per_k

    def cop(self, t_sup: float, t_air: float) -> float:
        return carnot_cop(self.eta, t_sup - self.lift_e, t_air + self.lift_c, self.cop_min, self.cop_max)

    def full_free(self, t_air, t_sup, t_ret) -> bool:
        return False

    def hour_at_air(self, q_kw, t_sup, t_ret, t_air) -> UnitHour:
        if q_kw <= 0.0:
            return UnitHour(0.0, 0.0, 0.0, "off", 0.0, t_sup, t_air, 0.0)
        comp = q_kw / self.cop(t_sup, t_air)
        return UnitHour(comp, self.fan_spec * q_kw, 0.0, "mechanical", 1.0, t_sup, t_air,
                        heat_rejected_kw=q_kw + comp)

    def capacity_kw(self, t_air_on, t_sup, t_ret) -> float:
        if self.rated_kw is None or self.rating_ambient_c is None or self.derate_per_k is None:
            raise ValueError("sizing needs rated_kw, rating_ambient_c and derate_per_k")
        return derated(self.rated_kw, self.derate_per_k, self.rating_ambient_c, t_air_on)
