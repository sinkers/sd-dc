"""A water loop: its heat, temperatures, heat-rejection bank, redundancy, storage
and parasitics, and its sizing at the design point.

Heat to the loop, kW:
    Q = IT x share_of_it x (1 + extra_fraction_of_share) + IT x extra_fraction_of_it
(the extras are parasitic heat that lands in this loop: fan wall fans in the air
loop, CDU pumps in the facility loop).

Parasitic power is on the loop's IT share, as the reference options model has it:
    pumps = pump_kw_per_kw x IT x share,  terminal fans = terminal_fan_kw_per_kw x IT x share

Sizing (spec 5.4):
    recharge uplift = Q x ride_through_min / recharge_min      (reported on its own line)
    peak duty       = Q + recharge uplift
    capacity        = capacity_kw(air on at design, supply)
    duty units      = ceil(peak duty / capacity); installed = duty + n_plus
    loading at N    = peak duty / (duty x capacity)
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .params import Node
from .units import Adiabatic, DryCooler, FreeCoolingChiller, UnitHour

FC_KEYS = ("fc_approach_full", "fc_approach_zero", "eta_carnot", "t_lift_evap", "t_lift_cond", "cop_min",
           "cop_max", "chiller_fan_spec", "fan_floor", "ua_exp")
DC_KEYS = ("dc_approach", "dc_fan_spec", "fan_floor", "ua_exp")


@dataclass
class LoopHour:
    q_kw: float
    unit: UnitHour
    pump_kw: float
    terminal_fan_kw: float
    over_target: bool
    over_limit: bool


class Loop:
    def __init__(self, node: Node, root: Node):
        self.id = node.text("id")
        self.role = node.text("role", "")
        heat = node.sub("heat")
        self.share = heat.num("share_of_it")
        self.extra_it = heat.num_opt("extra_fraction_of_it") or 0.0
        self.extra_share = heat.num_opt("extra_fraction_of_share") or 0.0
        self.t_sup = node.num("t_supply_c")
        self.t_ret = node.num("t_return_c")
        if self.t_ret <= self.t_sup:
            raise ValueError(f"loop {self.id}: return {self.t_ret} C must be above supply {self.t_sup} C")
        self.t_limit = node.num_opt("t_supply_limit_c")

        self.units_node = units = node.sub("units")
        self.type = units.text("type")
        if self.type == "fc_chiller":
            u = node.sub("units", fallback=root.sub("approach_band"))
            self.inner = FreeCoolingChiller(formulation=units.text("formulation"),
                                            **{k: u.num(k) for k in FC_KEYS},
                                            rated_kw=u.num_opt("rated_kw"),
                                            rating_ambient_c=u.num_opt("rating_ambient_c"),
                                            derate_per_k=u.num_opt("derate_per_k"))
        elif self.type == "dry_cooler":
            u = node.sub("units", fallback=root.sub("dry_cooler"))
            self.inner = DryCooler(**{k: u.num(k) for k in DC_KEYS}, rated_kw=u.num_opt("rated_kw"))
        else:
            raise ValueError(f"loop {self.id}: unknown unit type {self.type!r}")
        self.model = units.text("model", self.type)

        ad = units.sub("adiabatic", fallback=root.sub("adiabatic"))
        self.unit = self.inner
        self.adiabatic = None
        if ad.flag("enabled", False) and ad.text("strategy") != "off":
            strategy = ad.text("strategy")
            self.adiabatic = Adiabatic(
                self.inner, strategy=strategy, effectiveness=ad.num("effectiveness"),
                overspray=ad.num("overspray"), air_dT_design=ad.num("air_dT_design"),
                max_drop_k=ad.num_opt("max_drop_k"),
                switch_on_db_c=ad.num("switch_on_db_c") if strategy == "E2" else None,
                water_basis=ad.text("water_basis", "rejected_heat"))
            self.unit = self.adiabatic
        self.n_plus = units.sub("redundancy").int("n_plus")

        st = node.sub("storage")
        self.ride = st.num_opt("ride_through_min")
        self.recharge = st.num("recharge_min") if self.ride else None
        para = node.sub("parasitics")
        self.pump_spec = para.num_opt("pump_kw_per_kw") or 0.0
        self.tfan_spec = para.num_opt("terminal_fan_kw_per_kw") or 0.0

    # ---- heat

    def base_kw(self, it_kw: float) -> float:
        return it_kw * self.share

    def heat_kw(self, it_kw: float) -> float:
        return it_kw * self.share * (1.0 + self.extra_share) + it_kw * self.extra_it

    # ---- one hour

    def hour(self, it_kw: float, t_db: float, t_wb: float, q_kw: float | None = None) -> LoopHour:
        q = self.heat_kw(it_kw) if q_kw is None else q_kw
        uh = self.unit.hour(q, self.t_sup, self.t_ret, t_db, t_wb)
        base = self.base_kw(it_kw)
        over_t = uh.t_supply_achieved_c > self.t_sup + 0.05
        over_l = self.t_limit is not None and uh.t_supply_achieved_c > self.t_limit + 0.05
        return LoopHour(q, uh, self.pump_spec * base, self.tfan_spec * base, over_t, over_l)

    def air_on_design(self, t_db: float, t_wb: float) -> tuple[float, bool]:
        if self.adiabatic is None:
            return t_db, False
        return self.adiabatic.air_on(t_db, t_wb, self.t_sup, self.t_ret)

    # ---- sizing

    def size(self, it_kw: float, design_db: float, design_wb: float) -> dict:
        q = self.heat_kw(it_kw)
        uplift = q * self.ride / self.recharge if self.ride else 0.0
        peak = q + uplift
        air_on, pads = self.air_on_design(design_db, design_wb)
        out = {"loop_heat_kw": q, "recharge_uplift_kw": uplift,
               "storage": ({"ride_through_min": self.ride, "recharge_min": self.recharge} if self.ride else None),
               "peak_duty_kw": peak, "air_on_c": air_on, "pads_on": pads, "unit_type": self.type,
               "model": self.model, "n_plus": self.n_plus}
        try:
            cap = self.unit.capacity_kw(air_on, self.t_sup, self.t_ret)
        except ValueError as e:
            out["not_sized"] = str(e)
            return out
        if cap <= 0:
            out["not_sized"] = f"no capacity at {air_on:.1f} C air on"
            return out
        duty = math.ceil(peak / cap - 1e-9)
        out.update(unit_rated_kw=self.inner.rated_kw, unit_capacity_kw=cap, duty=duty,
                   installed=duty + self.n_plus, loading_at_n=peak / (duty * cap))
        ra = getattr(self.inner, "rating_ambient_c", None)
        if ra is not None:
            out["rating_ambient_c"] = ra
            out["margin_to_rating_ambient_k"] = ra - air_on
        return out
