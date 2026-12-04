"""Free-cooling chiller.

`approach_band` is the reference options model's formulation, ported exactly:

- Free-cooling fraction f is 1 when air <= supply - fc_approach_full, 0 when
  air >= return - fc_approach_zero, linear between.
- Compressor COP = eta_carnot x Te / (Tc - Te), Te = supply - t_lift_evap,
  Tc = air + t_lift_cond (kelvin; the lift is floored at 1 K), clamped to
  [cop_min, cop_max]. Compressor kW = (1 - f) Q / COP.
- Fans: chiller_fan_spec x Q at full speed in mixed and mechanical mode. In full
  free cooling the coil at full airflow would reject
  Q_full = Q (return - air) / (return - (supply - fc_approach_full)); airflow
  x = (Q / Q_full)^(1 / ua_exp) and fan power follows the cube law with a
  fan_floor minimum.

`ua_crossover` (liquid-twin's UA formulation) comes in Phase 4 and refuses until then.
"""

from __future__ import annotations

from .base import Unit, UnitHour, derated

KELVIN = 273.15


class FreeCoolingChiller(Unit):
    def __init__(self, *, formulation: str, fc_approach_full: float, fc_approach_zero: float,
                 eta_carnot: float, t_lift_evap: float, t_lift_cond: float, cop_min: float, cop_max: float,
                 chiller_fan_spec: float, fan_floor: float, ua_exp: float,
                 rated_kw: float | None = None, rating_ambient_c: float | None = None,
                 derate_per_k: float | None = None):
        if formulation != "approach_band":
            raise NotImplementedError(f"fc_chiller formulation {formulation!r} is Phase 4; use approach_band")
        self.full, self.zero = fc_approach_full, fc_approach_zero
        self.eta, self.lift_e, self.lift_c = eta_carnot, t_lift_evap, t_lift_cond
        self.cop_min, self.cop_max = cop_min, cop_max
        self.fan_spec, self.fan_floor, self.ua_exp = chiller_fan_spec, fan_floor, ua_exp
        self.rated_kw, self.rating_ambient_c, self.derate_per_k = rated_kw, rating_ambient_c, derate_per_k

    def cop(self, t_sup: float, t_air: float) -> float:
        te = t_sup - self.lift_e + KELVIN
        tc = t_air + self.lift_c + KELVIN
        c = self.eta * te / max(tc - te, 1.0)
        return max(self.cop_min, min(c, self.cop_max))

    def free_fraction(self, t_sup: float, t_ret: float, t_air: float) -> float:
        span = (t_ret - self.zero) - (t_sup - self.full)
        return max(0.0, min(1.0, (t_ret - self.zero - t_air) / span))

    def full_free(self, t_air, t_sup, t_ret) -> bool:
        return self.free_fraction(t_sup, t_ret, t_air) >= 1.0

    def hour_at_air(self, q_kw, t_sup, t_ret, t_air) -> UnitHour:
        if q_kw <= 0.0:
            return UnitHour(0.0, 0.0, 1.0, "off", 0.0, t_sup, t_air, 0.0)
        f = self.free_fraction(t_sup, t_ret, t_air)
        fan_full = self.fan_spec * q_kw
        if f >= 1.0:
            cap_full = q_kw * (t_ret - t_air) / (t_ret - (t_sup - self.full))
            x = min(1.0, (q_kw / cap_full) ** (1.0 / self.ua_exp))
            free_kw = q_kw
            return UnitHour(0.0, fan_full * max(self.fan_floor, x ** 3), 1.0, "free", x, t_sup, t_air,
                            heat_rejected_kw=free_kw)
        comp = (1.0 - f) * q_kw / self.cop(t_sup, t_air)
        mode = "mechanical" if f <= 0.0 else "mixed"
        # rejected = free-cooled part + mechanically cooled part + compressor work
        rejected = f * q_kw + (1.0 - f) * q_kw + comp
        return UnitHour(comp, fan_full, f, mode, 1.0, t_sup, t_air, heat_rejected_kw=rejected)

    def capacity_kw(self, t_air_on, t_sup, t_ret) -> float:
        if self.rated_kw is None or self.rating_ambient_c is None or self.derate_per_k is None:
            raise ValueError("sizing needs rated_kw, rating_ambient_c and derate_per_k")
        return derated(self.rated_kw, self.derate_per_k, self.rating_ambient_c, t_air_on)
