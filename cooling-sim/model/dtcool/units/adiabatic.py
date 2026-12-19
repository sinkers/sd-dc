"""Adiabatic pre-cooling wrapped round any air-cooled unit.

Pads on:   t_air_on = t_db - eff (t_db - t_wb), no lower than t_db - max_drop_k
Air mass:  m_air = (Q + comp) / (cp dT_air_design) x airflow_fraction       kg/s
Water:     m_air cp (t_db - t_air_on) / h_fg x 3600 x overspray              L/h

Strategies: E1 pads on whenever the dry unit would not be in full free cooling;
E2 pads on above switch_on_db_c only; off.

`water_basis` "loop_heat_full_airflow" reproduces the reference options model's
option C, which took m_air from the loop heat alone at full airflow. The
default, "rejected_heat", is the formula above.
"""

from __future__ import annotations

from dataclasses import replace

from ..params import CONSTANTS
from ..psychro import adiabatic_air_off
from .base import Unit, UnitHour

CP = CONSTANTS["cp_air"].value
HFG = CONSTANTS["h_fg"].value


class Adiabatic(Unit):
    def __init__(self, inner: Unit, *, strategy: str, effectiveness: float, overspray: float,
                 air_dT_design: float, max_drop_k: float | None = None, switch_on_db_c: float | None = None,
                 water_basis: str = "rejected_heat"):
        if strategy == "E2" and switch_on_db_c is None:
            raise ValueError("strategy E2 needs switch_on_db_c")
        if strategy not in ("E1", "E2", "off"):
            raise ValueError(f"unknown adiabatic strategy {strategy!r}")
        self.inner = inner
        self.strategy, self.eff, self.overspray = strategy, effectiveness, overspray
        self.dT, self.max_drop, self.switch_on = air_dT_design, max_drop_k, switch_on_db_c
        self.basis = water_basis
        self.rated_kw = inner.rated_kw

    def air_on(self, t_db, t_wb, t_sup, t_ret) -> tuple[float, bool]:
        if self.strategy == "E1":
            on = not self.inner.full_free(t_db, t_sup, t_ret)
        elif self.strategy == "E2":
            on = t_db > self.switch_on
        else:
            on = False
        if not on:
            return t_db, False
        t = adiabatic_air_off(t_db, t_wb, self.eff, self.max_drop)
        return (t, True) if t < t_db - 1e-9 else (t_db, False)

    def water_l(self, q_kw, uh: UnitHour, t_db) -> float:
        if self.basis == "loop_heat_full_airflow":
            m_air = q_kw / (CP * self.dT)
        else:
            m_air = (q_kw + uh.comp_kw) / (CP * self.dT) * uh.airflow_fraction
        return m_air * CP * (t_db - uh.air_on_c) / HFG * 3600.0 * self.overspray

    def hour(self, q_kw, t_sup, t_ret, t_db, t_wb) -> UnitHour:
        t_air, on = self.air_on(t_db, t_wb, t_sup, t_ret)
        uh = self.inner.hour_at_air(q_kw, t_sup, t_ret, t_air)
        if not on or q_kw <= 0.0:
            return uh
        return replace(uh, pads_on=True, water_l=self.water_l(q_kw, uh, t_db))

    def full_free(self, t_air, t_sup, t_ret) -> bool:
        return self.inner.full_free(t_air, t_sup, t_ret)

    def capacity_kw(self, t_air_on, t_sup, t_ret) -> float:
        return self.inner.capacity_kw(t_air_on, t_sup, t_ret)
