"""The site: loops, parasitics and electrical losses to a site hour.

    mech      = compressors + unit fans + unit auxiliaries (condenser water and spray pumps)
                + loop pumps + terminal (fan wall) fans
    UPS loss  = IT / ups_eff - IT                      (IT path)
    mech UPS  = pumps / mech_ups_eff - pumps           (pumps on the mechanical UPS)
    subtotal  = IT + UPS loss + mech + mech UPS loss + house
    site kW   = subtotal / tx_eff                      (transformer losses on everything)
    PUE       = site kW / IT
"""

from __future__ import annotations

from .loop import Loop
from .params import SiteFile


class Site:
    def __init__(self, sf: SiteFile):
        r = sf.root()
        self.sf = sf
        self.id, self.name = sf.id, sf.name
        it = r.sub("it")
        self.it_kw = it.num("kw")
        if it.text("profile", "flat") != "flat":
            raise NotImplementedError("only a flat IT profile is modelled (open item: hourly IT load profile)")
        self.loops = [Loop(r.loop(lid), r) for lid in r.loop_ids()]
        el = r.sub("electrical")
        self.ups_eff = el.num("ups_eff")
        self.mech_ups_eff = el.num("mech_ups_eff")
        self.tx_eff = el.num("tx_eff")
        self.house_kw = el.num("house_kw")
        cl = r.sub("climate")
        self.design_db = cl.num("design_db_c")
        self.design_wb = cl.num("design_wb_c")
        self.design_source = cl.param("design_db_c").source
        sup = r.sub("supply")
        self.firm_kw = sup.num_opt("firm_kw")
        self.flexible_kw = sup.num_opt("flexible_kw")
        tar = r.sub("tariffs")
        self.price_mwh = tar.num_opt("energy_per_mwh")
        self.price_kl = tar.num_opt("water_per_kl")

    def shares_sum(self) -> float:
        return sum(lp.share for lp in self.loops)

    def hour(self, t_db: float, t_wb: float, it_kw: float | None = None, recharging: bool = False) -> dict:
        it = self.it_kw if it_kw is None else it_kw
        lhs = []
        for lp in self.loops:
            q = None
            if recharging and lp.ride:
                q = lp.heat_kw(it) * (1.0 + lp.ride / lp.recharge)
            lhs.append(lp.hour(it, t_db, t_wb, q))
        comp = sum(h.unit.comp_kw for h in lhs)
        ufan = sum(h.unit.fan_kw for h in lhs)
        uaux = sum(h.unit.aux_kw for h in lhs)
        pump = sum(h.pump_kw for h in lhs)
        tfan = sum(h.terminal_fan_kw for h in lhs)
        ups_loss = it / self.ups_eff - it
        mech_ups_loss = pump / self.mech_ups_eff - pump
        sub = it + ups_loss + comp + ufan + uaux + pump + tfan + mech_ups_loss + self.house_kw
        total = sub / self.tx_eff
        return {"site_kw": total, "it_kw": it, "comp_kw": comp, "unit_fan_kw": ufan, "unit_aux_kw": uaux, "pump_kw": pump,
                "terminal_fan_kw": tfan, "ups_loss_kw": ups_loss, "mech_ups_loss_kw": mech_ups_loss,
                "house_kw": self.house_kw, "tx_loss_kw": total - sub,
                "water_l": sum(h.unit.water_l for h in lhs), "loops": lhs}
