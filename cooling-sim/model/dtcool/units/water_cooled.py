"""Water-cooled chiller plant: chillers, open cooling towers and an optional
waterside economiser (plate heat exchanger between the tower water and the loop).

Tower water leaves at wet bulb + tower_approach_k at full airflow (a fixed
approach; real approach widens as the wet bulb falls, so this is optimistic in
cold weather and the tower fan floor hides most of it).

Economiser (`economiser` true): the plate exchanger cools the loop return to
tower water + wse_approach_k, so the free fraction is

    f = (return - (tower + wse_approach)) / (return - supply),  clamped to [0, 1]

- f = 1, full free cooling: the towers need only make supply - wse_approach.
  Full airflow would reject Q (hot - wb) / (hot - (needed - tower_approach)),
  hot = return - wse_approach; airflow x = (Q / that)^(1 / ua_exp), fans by the
  cube law with fan_floor. No compressor.
- f < 1: the chillers carry (1 - f) Q with condenser water at
  max(tower, min_condenser_c). COP = eta_carnot x Te / (Tc - Te),
  Te = supply - t_lift_evap, Tc = condenser water + cond_range_k + t_lift_cond,
  clamped to [cop_min, cop_max]. Tower fans at full speed on Q + compressor.

Condenser water pumps: cw_pump_spec x heat rejected, every hour the plant runs
(reported as auxiliary power). Water: evaporation, blowdown and drift on the
heat rejected (`evaporative.water_l`).

Capacity for sizing: rated_kw at the rating wet bulb, linear derate above it.
"""

from __future__ import annotations

from .base import Unit, UnitHour, airflow_for, carnot_cop, derated, fan_power
from .evaporative import water_l


class WaterCooledChiller(Unit):
    basis = "wb"

    def __init__(self, *, economiser: bool, tower_approach_k: float, wse_approach_k: float, cond_range_k: float,
                 min_condenser_c: float, eta_carnot: float, t_lift_evap: float, t_lift_cond: float,
                 cop_min: float, cop_max: float, tower_fan_spec: float, cw_pump_spec: float, fan_floor: float,
                 ua_exp: float, latent_fraction: float, cycles: float, drift_fraction: float,
                 rated_kw: float | None = None, rating_wb_c: float | None = None,
                 derate_per_k: float | None = None):
        self.economiser = economiser
        self.approach, self.wse, self.cond_range, self.min_cond = (tower_approach_k, wse_approach_k,
                                                                    cond_range_k, min_condenser_c)
        self.eta, self.lift_e, self.lift_c = eta_carnot, t_lift_evap, t_lift_cond
        self.cop_min, self.cop_max = cop_min, cop_max
        self.fan_spec, self.pump_spec, self.fan_floor, self.ua_exp = tower_fan_spec, cw_pump_spec, fan_floor, ua_exp
        self.latent, self.cycles, self.drift = latent_fraction, cycles, drift_fraction
        self.rated_kw, self.rating_wb_c, self.derate_per_k = rated_kw, rating_wb_c, derate_per_k

    def tower_c(self, t_wb: float) -> float:
        return t_wb + self.approach

    def free_fraction(self, t_sup: float, t_ret: float, t_wb: float) -> float:
        if not self.economiser:
            return 0.0
        return max(0.0, min(1.0, (t_ret - (self.tower_c(t_wb) + self.wse)) / (t_ret - t_sup)))

    def cop(self, t_sup: float, t_cw: float) -> float:
        return carnot_cop(self.eta, t_sup - self.lift_e, t_cw + self.cond_range + self.lift_c,
                          self.cop_min, self.cop_max)

    def full_free(self, t_air, t_sup, t_ret) -> bool:
        return self.free_fraction(t_sup, t_ret, t_air) >= 1.0

    def hour(self, q_kw, t_sup, t_ret, t_db, t_wb) -> UnitHour:
        return self.hour_at_air(q_kw, t_sup, t_ret, t_wb)

    def hour_at_air(self, q_kw, t_sup, t_ret, t_air) -> UnitHour:
        t_wb = t_air
        if q_kw <= 0.0:
            return UnitHour(0.0, 0.0, 1.0, "off", 0.0, t_sup, t_wb, 0.0)
        f = self.free_fraction(t_sup, t_ret, t_wb)
        if f >= 1.0:
            hot = t_ret - self.wse
            design_wb = (t_sup - self.wse) - self.approach
            x = airflow_for((hot - t_wb) / (hot - design_wb), self.ua_exp)
            return UnitHour(0.0, fan_power(self.fan_spec * q_kw, x, self.fan_floor), 1.0, "free", x, t_sup, t_wb,
                            heat_rejected_kw=q_kw, aux_kw=self.pump_spec * q_kw,
                            water_l=water_l(q_kw, self.latent, self.cycles, self.drift, t_ret - t_sup))
        t_cw = max(self.tower_c(t_wb), self.min_cond)
        comp = (1.0 - f) * q_kw / self.cop(t_sup, t_cw)
        rej = q_kw + comp
        return UnitHour(comp, self.fan_spec * rej, f, "mechanical" if f <= 0.0 else "mixed", 1.0, t_sup, t_wb,
                        heat_rejected_kw=rej, aux_kw=self.pump_spec * rej,
                        water_l=water_l(rej, self.latent, self.cycles, self.drift, self.cond_range))

    def capacity_kw(self, t_air_on, t_sup, t_ret) -> float:
        if self.rated_kw is None or self.rating_wb_c is None or self.derate_per_k is None:
            raise ValueError("sizing needs rated_kw, rating_wb_c and derate_per_k")
        return derated(self.rated_kw, self.derate_per_k, self.rating_wb_c, t_air_on)
